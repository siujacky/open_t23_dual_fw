/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_audio.c - Clean-room GPL-2.0-or-later audio, voice status prompt player,
 * chime, and siren controller for Ingenic T23N Dual-Lens (O-KAM QC6, audio.ko
 * T23 AMIC /dev/dsp ioctl ABI, Speaker PA GPIO 63).
 */
#define _POSIX_C_SOURCE 200809L
#include <dirent.h>
#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "t23_audio_ao.h"
#include "t23_dual_hw_map.h"

static volatile sig_atomic_t g_audio_stop = 0;

static void on_audio_term(int sig) {
    (void)sig;
    g_audio_stop = 1;
}

static int run_self_test(void) {
    const int16_t probes[] = { -32000, -8192, -1024, -128, 0, 128, 1024, 8192, 32000 };
    for (size_t i = 0; i < sizeof(probes) / sizeof(probes[0]); i++) {
        uint8_t u = t23_pcm16_to_ulaw(probes[i]);
        int16_t back = t23_ulaw_to_pcm16(u);
        int diff = (int)back - (int)probes[i];
        if (diff < 0) diff = -diff;
        int tol = (abs((int)probes[i]) / 16) + 64;
        if (diff > tol) {
            fprintf(stderr, "FAIL: ulaw roundtrip mismatch for %d -> 0x%02x -> %d\n", probes[i], u, back);
            return 1;
        }
    }
    printf("{\"ok\":true,\"self_test\":\"ulaw_pass\",\"sample_rate\":8000,\"spk_gpio\":%d,\"abi\":\"t23_amic_ioctl\"}\n",
           T23_GPIO_SPK_PA);
    return 0;
}

static void json_print_escaped(const char *s) {
    putchar('"');
    if (s) {
        for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
            unsigned char c = *p;
            if (c == '"' || c == '\\') { putchar('\\'); putchar((int)c); }
            else if (c < 0x20u || c >= 0x7fu) printf("\\u%04x", (unsigned)c);
            else putchar((int)c);
        }
    }
    putchar('"');
}

static int parse_int_strict(const char *s, int lo, int hi, int *out) {
    if (!s || !s[0]) return -1;
    errno = 0;
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0' || v < lo || v > hi) return -1;
    *out = (int)v;
    return 0;
}

static int play_tone_seq(const double *freqs, const int *frames_per_step, size_t steps, int gain) {
    struct t23_ao_handle ao;
    if (t23_ao_open_stop(&ao, T23_AO_RATE_8K, gain, &g_audio_stop) != 0) {
        return 1; /* no /dev/dsp or cancelled */
    }
    int16_t silence[T23_AO_FRAG_SAMPLES_8K];
    memset(silence, 0, sizeof silence);
    for (int i = 0; i < 2 && !g_audio_stop; i++) (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);

    int16_t frame[T23_AO_FRAG_SAMPLES_8K];
    double phase = 0.0;
    for (size_t s = 0; s < steps && !g_audio_stop; s++) {
        for (int f = 0; f < frames_per_step[s] && !g_audio_stop; f++) {
            for (size_t i = 0; i < T23_AO_FRAG_SAMPLES_8K; i++) {
                if (freqs[s] <= 0.0) {
                    frame[i] = 0;
                } else {
                    phase += 2.0 * 3.14159265358979323846 * freqs[s] / (double)T23_AO_RATE_8K;
                    frame[i] = (int16_t)(sin(phase) * 18000.0);
                }
            }
            if (t23_ao_write_frag(&ao, frame, T23_AO_FRAG_SAMPLES_8K) != 0) goto done;
        }
    }
    for (int i = 0; i < 3 && !g_audio_stop; i++) (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);
done:
    t23_ao_close_abort(&ao, g_audio_stop ? 1 : 0);
    return 0;
}

static int play_beep(int gain) {
    const double freqs[2] = { 1046.5, 1318.5 }; /* C6 -> E6 crisp confirmation chime */
    const int steps[2] = { 5, 6 };              /* 100 ms + 120 ms */
    int sim = play_tone_seq(freqs, steps, 2, gain);
    if (sim) {
        printf("{\"ok\":true,\"tone\":\"beep\",\"audio\":\"simulated_no_dsp\",\"gain\":%d}\n", gain);
    } else {
        printf("{\"ok\":true,\"tone\":\"beep\",\"gain\":%d}\n", gain);
    }
    return 0;
}

static int play_siren(int seconds, int gain) {
    if (seconds < 1) seconds = 1;
    if (seconds > 30) seconds = 30;
    struct t23_ao_handle ao;
    if (t23_ao_open_stop(&ao, T23_AO_RATE_8K, gain, &g_audio_stop) != 0) {
        if (g_audio_stop) {
            printf("{\"ok\":true,\"siren\":\"cancelled\",\"seconds\":%d}\n", seconds);
            return 0;
        }
        printf("{\"ok\":true,\"siren\":\"simulated_no_dsp\",\"seconds\":%d}\n", seconds);
        return 0;
    }
    int16_t silence[T23_AO_FRAG_SAMPLES_8K];
    memset(silence, 0, sizeof silence);
    /* 60 ms PA wake-up lead-in so PB31 speaker amp unmutes cleanly before first sweep */
    for (int i = 0; i < 3 && !g_audio_stop; i++) {
        (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);
    }

    int16_t frame[T23_AO_FRAG_SAMPLES_8K];
    int total_frames = seconds * 50; /* 20 ms per fragment */
    double phase = 0.0;
    for (int f = 0; f < total_frames && !g_audio_stop; f++) {
        /* Loud continuous sweeping alarm siren: 950 Hz <-> 2100 Hz (1.0 s cycle) */
        int cyc = f % 50;
        double tri = (cyc < 25) ? ((double)cyc / 25.0) : ((double)(50 - cyc) / 25.0);
        double freq = 950.0 + tri * 1150.0;
        for (size_t i = 0; i < T23_AO_FRAG_SAMPLES_8K; i++) {
            phase += 2.0 * 3.14159265358979323846 * freq / (double)T23_AO_RATE_8K;
            if (phase > 6.28318530717958647692) phase -= 6.28318530717958647692;
            frame[i] = (int16_t)(sin(phase) * 29500.0);
        }
        if (t23_ao_write_frag(&ao, frame, T23_AO_FRAG_SAMPLES_8K) != 0) break;
    }

    /* 100 ms silence tail before audio.ko powers off PB31 speaker amp */
    for (int i = 0; i < 5 && !g_audio_stop; i++) {
        (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);
    }
    t23_ao_close_abort(&ao, g_audio_stop ? 1 : 0);
    printf("{\"ok\":true,\"siren\":\"done\",\"seconds\":%d,\"gain\":%d}\n", seconds, gain);
    return 0;
}

static int list_prompts(void) {
    const char *sdir = getenv("T23_SOUNDS_DIR");
    if (!sdir || !sdir[0]) sdir = "/usr/share/sounds";
    DIR *dp = opendir(sdir);
    fputs("{\"ok\":true,\"sounds_dir\":", stdout);
    json_print_escaped(sdir);
    printf(",\"muted\":%s,\"prompts\":[", t23_voice_muted_in_conf() ? "true" : "false");
    int first = 1;
    if (dp) {
        struct dirent *de;
        while ((de = readdir(dp)) != NULL) {
            size_t len = strlen(de->d_name);
            if (len > 5 && !strcmp(de->d_name + len - 5, ".ulaw")) {
                char stem[64];
                size_t slen = len - 5;
                if (slen >= sizeof stem) continue;
                memcpy(stem, de->d_name, slen);
                stem[slen] = '\0';
                if (!t23_valid_prompt_name(stem)) continue;
                printf("%s\"%s\"", first ? "" : ",", stem);
                first = 0;
            }
        }
        closedir(dp);
    }
    printf("]}\n");
    return 0;
}

int main(int argc, char **argv) {
    int gain = (int)T23_AO_DEFAULT_GAIN;
    int gain_set = 0;
    int vol_pct = 90;
    int force = 0;

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_audio_term;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0; /* no SA_RESTART so SIGTERM interrupts blocked flock/ioctl promptly */
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGINT, &sa, NULL);

    const char *pos[4] = { NULL, NULL, NULL, NULL };
    int npos = 0;
    int self_test = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--gain")) {
            if (i + 1 >= argc || parse_int_strict(argv[++i], 0, 31, &gain) != 0) {
                fprintf(stderr, "ERROR: invalid --gain value (0..31)\n");
                return 2;
            }
            gain_set = 1;
        } else if (!strcmp(argv[i], "--vol")) {
            if (i + 1 >= argc || parse_int_strict(argv[++i], 0, 100, &vol_pct) != 0) {
                fprintf(stderr, "ERROR: invalid --vol value (0..100)\n");
                return 2;
            }
        } else if (!strcmp(argv[i], "--force")) {
            force = 1;
        } else if (!strcmp(argv[i], "--self-test")) {
            self_test = 1;
        } else if (argv[i][0] == '-' && argv[i][1] != '\0') {
            /* Allow negative numeric positional argument to be rejected cleanly by subcommand */
            if (npos > 0 && !strcmp(pos[0], "siren") && isdigit((unsigned char)argv[i][1])) {
                if (npos < 4) pos[npos++] = argv[i];
            } else {
                fprintf(stderr, "ERROR: unknown option '%s'\n", argv[i]);
                return 2;
            }
        } else {
            if (npos < 4) pos[npos++] = argv[i];
            else {
                fprintf(stderr, "ERROR: too many arguments\n");
                return 2;
            }
        }
    }

    if (self_test) return run_self_test();
    if (npos >= 1 && !strcmp(pos[0], "list")) return list_prompts();
    if (npos >= 1 && !strcmp(pos[0], "beep")) return play_beep(gain);
    if (npos >= 1 && !strcmp(pos[0], "siren")) {
        int sec = 3;
        if (npos >= 2) {
            if (parse_int_strict(pos[1], 1, 30, &sec) != 0) {
                fprintf(stderr, "ERROR: invalid siren seconds (1..30)\n");
                return 2;
            }
        }
        return play_siren(sec, gain_set ? gain : 30);
    }
    if (npos >= 1 && !strcmp(pos[0], "voice")) {
        if (npos < 2) {
            fprintf(stderr, "ERROR: voice requires a prompt name\n");
            return 2;
        }
        size_t played = 0;
        if (t23_play_voice_prompt_stop(pos[1], gain, vol_pct, force, &played, &g_audio_stop) != 0) {
            fprintf(stderr, "ERROR: voice prompt '%s' invalid or missing\n", pos[1]);
            return 1;
        }
        printf("{\"ok\":true,\"voice\":\"%s\",\"samples\":%zu,\"gain\":%d,\"vol\":%d}\n",
               pos[1], played, gain, vol_pct);
        return 0;
    }
    if (npos >= 1) {
        fprintf(stderr, "ERROR: unknown command '%s'\n", pos[0]);
        return 2;
    }

    printf("{\"ok\":true,\"device\":\"%s\",\"present\":%s,\"sample_rate\":8000,"
           "\"spk_gpio\":%d,\"abi\":\"t23_amic_ioctl\",\"muted\":%s}\n",
           T23_DEV_DSP, access(T23_DEV_DSP, F_OK) == 0 ? "true" : "false",
           T23_GPIO_SPK_PA, t23_voice_muted_in_conf() ? "true" : "false");
    return 0;
}
