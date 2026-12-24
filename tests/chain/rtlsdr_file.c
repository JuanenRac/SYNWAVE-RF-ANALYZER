/* =============================================================================
 * SYNWAVE - tests/chain/rtlsdr_file.c
 * Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
 * GPL-3.0-or-later - see LICENSE
 * =============================================================================
 * A stand-in for librtlsdr, loaded with LD_PRELOAD, so that a receiver that only reads from a tuner can be measured on a
 * recording: the samples of the file named by IQ_FILE (cu8, 2.048 MS/s) are handed out at the pace of a real tuner, and a
 * change of the tuned frequency shifts them, as retuning would. It implements only the calls of the public header that the
 * measured program makes. Nothing talks to a device.
 */
#include <math.h>
#include <rtl-sdr.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static int device;
static volatile double tuned, first_tuned;
static volatile int cancelled;

uint32_t rtlsdr_get_device_count(void) { return 1; }
const char *rtlsdr_get_device_name(uint32_t index) { (void)index; return "recording"; }
int rtlsdr_get_device_usb_strings(uint32_t index, char *manufact, char *product, char *serial) {
    (void)index;
    if (manufact) strcpy(manufact, "none");
    if (product) strcpy(product, "recording");
    if (serial) strcpy(serial, "0");
    return 0;
}
int rtlsdr_open(rtlsdr_dev_t **dev, uint32_t index) { (void)index; *dev = (rtlsdr_dev_t *)&device; return 0; }
int rtlsdr_close(rtlsdr_dev_t *dev) { (void)dev; return 0; }
int rtlsdr_reset_buffer(rtlsdr_dev_t *dev) { (void)dev; return 0; }
int rtlsdr_set_sample_rate(rtlsdr_dev_t *dev, uint32_t rate) { (void)dev; (void)rate; return 0; }
int rtlsdr_set_tuner_gain_mode(rtlsdr_dev_t *dev, int manual) { (void)dev; (void)manual; return 0; }
int rtlsdr_set_tuner_gain(rtlsdr_dev_t *dev, int gain) { (void)dev; (void)gain; return 0; }
int rtlsdr_get_tuner_gains(rtlsdr_dev_t *dev, int *gains) { (void)dev; if (gains) gains[0] = 100; return 1; }
int rtlsdr_cancel_async(rtlsdr_dev_t *dev) { (void)dev; cancelled = 1; return 0; }
int rtlsdr_set_center_freq(rtlsdr_dev_t *dev, uint32_t freq) {
    (void)dev;
    if (first_tuned == 0) first_tuned = freq;
    tuned = freq;
    return 0;
}

int rtlsdr_read_async(rtlsdr_dev_t *dev, rtlsdr_read_async_cb_t cb, void *ctx, uint32_t buf_num, uint32_t buf_len) {
    const char *path = getenv("IQ_FILE");
    FILE *f = path ? fopen(path, "rb") : NULL;
    if (!f) exit(2);
    (void)dev;
    (void)buf_num;
    if (buf_len == 0) buf_len = 16 * 16384;
    unsigned char *buf = malloc(buf_len);
    if (!buf) exit(2);
    double phase = 0;
    size_t got;
    while (!cancelled && (got = fread(buf, 1, buf_len, f)) > 0) {
        const double shift = tuned - first_tuned;
        if (shift != 0) {
            for (size_t i = 0; i + 1 < got; i += 2) {
                const double re = buf[i] - 127.5, im = buf[i + 1] - 127.5, c = cos(phase), s = sin(phase);
                double x = re * c - im * s + 128, y = re * s + im * c + 128;
                buf[i] = (unsigned char)(x < 0 ? 0 : x > 255 ? 255 : x);
                buf[i + 1] = (unsigned char)(y < 0 ? 0 : y > 255 ? 255 : y);
                phase = fmod(phase - 2 * 3.14159265358979323846 * shift / 2048000.0, 2 * 3.14159265358979323846);
            }
        }
        cb(buf, (uint32_t)got, ctx);
        const struct timespec pause = {0, (long)(got / 2 * 1000000000ULL / 2048000ULL % 1000000000ULL)};
        nanosleep(&pause, NULL);
    }
    sleep(1); /* lets the decoder finish what it holds */
    exit(0);
}
