// Logs what a 3DS game would see of the phone: motion, both cameras and the microphone
#include <3ds.h>
#include <math.h>
#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>

#define W 400
#define H 240
static FILE* out;
#define LOG(...) do { printf(__VA_ARGS__); fprintf(out, __VA_ARGS__); fflush(out); } while (0)

static u16* picture[2];
static Handle got[2];
static const u32 ports[2] = { PORT_CAM1, PORT_CAM2 };

static void describe(const char* name, const u16* p) {
    double r = 0, g = 0, b = 0, d = 0;
    for (int i = 0; i < W * H; i++) {
        r += (p[i] >> 11) * 8.2; g += ((p[i] >> 5) & 63) * 4.05; b += (p[i] & 31) * 8.2;
        if (i % W) d += abs((p[i] >> 5 & 63) - (p[i - 1] >> 5 & 63));
    }
    LOG("%s rgb=%.0f,%.0f,%.0f detail=%.2f\n", name, r / (W * H), g / (W * H), b / (W * H), d / (W * H));
}

int main(void) {
    gfxInitDefault();
    consoleInit(GFX_BOTTOM, NULL);
    out = fopen("sdmc:/phone-test.txt", "w");
    if (!out) return 1;
    HIDUSER_EnableAccelerometer();
    HIDUSER_EnableGyroscope();
    float coefficient = 1;
    HIDUSER_GetGyroscopeRawToDpsCoefficient(&coefficient);

    u32 micSize = 0x30000;
    u8* mic = memalign(0x1000, micSize);
    LOG("micInit %08lx\n", micInit(mic, micSize));
    u32 micData = micGetSampleDataSize();
    LOG("sampling %08lx\n", MICU_StartSampling(MICU_ENCODING_PCM16_SIGNED, MICU_SAMPLE_RATE_16360, 0, micData, true));

    LOG("camInit %08lx\n", camInit());
    u32 both = SELECT_IN1 | SELECT_OUT2;
    CAMU_SetSize(both, SIZE_CTR_TOP_LCD, CONTEXT_A);
    CAMU_SetOutputFormat(both, OUTPUT_RGB_565, CONTEXT_A);
    CAMU_SetFrameRate(both, FRAME_RATE_10);
    u32 unit[2];
    for (int i = 0; i < 2; i++) {
        picture[i] = memalign(0x1000, W * H * 2);
        CAMU_SetTrimming(ports[i], false);
        CAMU_GetMaxBytes(&unit[i], W, H);
        CAMU_SetTransferBytes(ports[i], unit[i], W, H);
    }
    LOG("activate %08lx\n", CAMU_Activate(both));
    CAMU_ClearBuffer(PORT_BOTH);
    for (int i = 0; i < 2; i++) LOG("receive %08lx\n", CAMU_SetReceiving(&got[i], picture[i], ports[i], W * H * 2, (s16)unit[i]));
    CAMU_StartCapture(PORT_BOTH);

    int pictures[2] = { 0, 0 };
    for (int frame = 1; aptMainLoop(); frame++) {
        hidScanInput();
        for (int i = 0; i < 2; i++) {
            if (got[i] && svcWaitSynchronization(got[i], 0) == 0) {
                svcCloseHandle(got[i]);
                got[i] = 0;
                if (++pictures[i] % 20 == 0) describe(i ? "outer" : "inner", picture[i]);
                CAMU_SetReceiving(&got[i], picture[i], ports[i], W * H * 2, (s16)unit[i]);
            }
        }
        if (frame % 120 == 0) {
            accelVector a; angularRate g;
            hidAccelRead(&a); hidGyroRead(&g);
            LOG("t=%d accel=%d,%d,%d gyro=%.1f,%.1f,%.1f dps pictures=%d,%d\n", frame / 60, a.x, a.y, a.z,
                g.x / coefficient, g.y / coefficient, g.z / coefficient, pictures[0], pictures[1]);
            const s16* s = (const s16*)mic;
            int n = 8000, crossings = 0, start = ((int)micGetLastSampleOffset() / 2 - n - 64 + (int)micData / 2) % ((int)micData / 2);
            double sum = 0;
            for (int i = 0; i < n; i++) {
                s16 x = s[(start + i) % (micData / 2)], y = s[(start + i + 1) % (micData / 2)];
                sum += (double)x * x;
                crossings += (x < 0) != (y < 0);
            }
            LOG("mic rms=%.0f tone=%.0f Hz\n", sqrt(sum / n), crossings / 2.0 * 16364 / n);
        }
        gfxFlushBuffers(); gfxSwapBuffers(); gspWaitForVBlank();
    }
    fclose(out);
    return 0;
}
