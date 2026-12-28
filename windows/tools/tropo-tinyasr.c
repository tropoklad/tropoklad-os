/* Необязательный помощник для опыта с TinyASR. Собирается отдельно от Тропо.
 * Вход: WAV PCM16 mono 16 kHz (стандартный заголовок 44 байта); выход: JSONL со словами.
 * Сама библиотека TinyASR и веса GPL-3.0-or-later, в пакет Тропо не входят. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "tinyasr.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static uint32_t le(const unsigned char *p, unsigned n)
{
    uint32_t result = 0;
    for (unsigned i = 0; i < n; ++i)
        result |= (uint32_t)p[i] << (8 * i);
    return result;
}

static int drain(tinyasr_file *file)
{
    const char *line;
    while ((line = tinyasr_file_next(file)) != NULL)
        if (puts(line) == EOF)
            return 0;
    return 1;
}

int main(int argc, char **argv)
{
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) == -1)
        return 2;
#endif
    if (argc != 4 || tinyasr_version() != 10)
        return 2;
    unsigned threads = strcmp(argv[3], "2") == 0 ? 2 : 1;
    char error[512] = {0};
    tinyasr_models *model = tinyasr_load_file(argv[1], argv[2], error, sizeof error);
    if (!model)
        return 3;
    tinyasr_set_threads(model, threads);
    tinyasr_file *file = tinyasr_file_new(model, "ru", 0, error, sizeof error);
    int status = 4;
    if (!file)
        goto done;
    unsigned char head[44];
    if (fread(head, 1, sizeof head, stdin) != sizeof head ||
        memcmp(head, "RIFF", 4) || memcmp(head + 8, "WAVEfmt ", 8) ||
        le(head + 16, 4) != 16 || le(head + 20, 2) != 1 ||
        le(head + 22, 2) != 1 || le(head + 24, 4) != 16000 ||
        le(head + 28, 4) != 32000 || le(head + 32, 2) != 2 ||
        le(head + 34, 2) != 16 || memcmp(head + 36, "data", 4))
        goto done;
    uint32_t left = le(head + 40, 4);
    if (!left || left > 16 * 32000 + 65536 || left % 2 || le(head + 4, 4) != left + 36)
        goto done;
    tinyasr_file_set_context(file, NULL, NULL, "Steam KCalc Wi-Fi Bluetooth Telegram Discord Firefox", 0);
    while (left) {
        unsigned char raw[8192];
        float pcm[4096];
        size_t count = left < sizeof raw ? left : sizeof raw;
        if (fread(raw, 1, count, stdin) != count)
            goto done;
        for (size_t i = 0; i < count / 2; ++i) {
            uint32_t v = le(raw + i * 2, 2);
            pcm[i] = (float)((int32_t)v - (v >= 32768 ? 65536 : 0)) / 32768.0f;
        }
        tinyasr_file_push(file, pcm, count / 2);
        if (!drain(file))
            goto done;
        left -= (uint32_t)count;
    }
    tinyasr_file_finish(file);
    if (drain(file) && fflush(stdout) == 0)
        status = 0;
done:
    tinyasr_file_free(file);
    tinyasr_free(model);
    return status;
}
