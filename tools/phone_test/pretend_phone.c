#include "media.inc"
#include "client.h"
#include "errors.h"
#include <math.h>
#include <stdio.h>
#include <time.h>

extern const char* gs_error;
static volatile int accelHz, gyroHz, mediaOn[3], over;
static volatile long frames;

static void motionState(uint16_t controller, uint8_t type, uint16_t hz) {
    printf("PC ASKS controller=%u type=0x%02x rate=%u\n", controller, type, hz);
    if (controller == 0xFFFF && type >= 0x10 && type <= 0x12) mediaOn[type - 0x10] = hz;
    else if (controller == 0 && type == LI_MOTION_TYPE_ACCEL) accelHz = hz;
    else if (controller == 0 && type == LI_MOTION_TYPE_GYRO) gyroHz = hz;
}
static void failed(int stage, int err) { printf("FAILED stage %s err %d\n", LiGetStageName(stage), err); }
static void ended(int err) { printf("ENDED by the PC, code %d\n", err); over = 1; }

static int frame(PDECODE_UNIT unit) { (void)unit; frames++; return DR_OK; }

static unsigned char* load(const char* path, int* length) {
    FILE* file = fopen(path, "rb");
    if (!file) { perror(path); exit(1); }
    unsigned char* data = malloc(60001);
    *length = fread(data + 1, 1, 60000, file);
    fclose(file);
    return data;
}

// phone ADDRESS KEYS PIN SECONDS FRONT.jpg BACK.jpg: pairs when needed, then plays a phone that lies still and tilted
int main(int argc, char** argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc < 7) return 2;
    SERVER_DATA server = { 0 };
    int ret = gs_init(&server, argv[1], 47989, argv[2], 0, true);
    if (ret != GS_OK) { printf("no Sunshine: %d %s\n", ret, gs_error); return 1; }
    if (!server.paired) {
        ret = gs_pair(&server, argv[3]);
        printf("pair: %d %s\n", ret, ret ? gs_error : "ok");
        if (ret) return 1;
        gs_init(&server, argv[1], 47989, argv[2], 0, true);
    }
    PAPP_LIST apps = NULL;
    if (gs_applist(&server, &apps) != GS_OK || !apps) { printf("no apps: %s\n", gs_error); return 1; }
    STREAM_CONFIGURATION config;
    LiInitializeStreamConfiguration(&config);
    config.width = 640; config.height = 480; config.fps = 30; config.bitrate = 1000; config.packetSize = 1024;
    config.streamingRemotely = STREAM_CFG_REMOTE;
    config.audioConfiguration = AUDIO_CONFIGURATION_STEREO;
    config.supportedVideoFormats = VIDEO_FORMAT_H264;
    config.encryptionFlags = ENCFLG_ALL;
    ret = gs_start_app(&server, &config, apps->id, false, true, 0);
    printf("launch %s: %d %s\n", apps->name, ret, ret ? gs_error : "ok");
    if (ret) return 1;
    CONNECTION_LISTENER_CALLBACKS events;
    LiInitializeConnectionCallbacks(&events);
    events.stageFailed = failed; events.connectionTerminated = ended; events.setMotionEventState = motionState;
    DECODER_RENDERER_CALLBACKS video;
    LiInitializeVideoCallbacks(&video);
    video.submitDecodeUnit = frame; video.capabilities = CAPABILITY_DIRECT_SUBMIT;
    ret = LiStartConnection(&server.serverInfo, &config, &events, &video, NULL, NULL, 0, NULL, 0);
    printf("stream: %d\n", ret);
    if (ret) return 1;

    int frontLength, backLength, err;
    unsigned char *front = load(argv[5], &frontLength), *back = load(argv[6], &backLength);
    front[0] = 0x11; back[0] = 0x12;
    uint8_t sources = 7;
    printf("sources offered: %d\n", sendMediaMessage(HTPC_PTYPE_SOURCES, &sources, 1, CTRL_CHANNEL_GENERIC, ENET_PACKET_FLAG_RELIABLE));
    OpusEncoder* encoder = opus_encoder_create(48000, 1, OPUS_APPLICATION_AUDIO, &err);
    LiSendControllerArrivalEvent(0, 1, LI_CTYPE_PS, 0, LI_CCAP_ACCEL | LI_CCAP_GYRO);
    long sent[5] = { 0 }, sample = 0;
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    for (long tick = 0; tick < atol(argv[4]) * 100 && !over; tick++) {
        // 3, 4 and 5 m/s2 and 10, 20 and 30 degrees a second tell every axis apart
        if (accelHz) sent[0] += LiSendControllerMotionEvent(0, LI_MOTION_TYPE_ACCEL, 3, 4, 5) == 0;
        if (gyroHz) sent[1] += LiSendControllerMotionEvent(0, LI_MOTION_TYPE_GYRO, 10, 20, 30) == 0;
        if (tick % 2 == 0 && mediaOn[0]) {
            opus_int16 pcm[960]; unsigned char packet[1000];
            for (int i = 0; i < 960; i++) pcm[i] = 12000 * sin(2 * M_PI * 440 * sample++ / 48000);
            int length = opus_encode(encoder, pcm, 960, packet, sizeof(packet));
            sent[2] += sendMediaMessage(HTPC_PTYPE_MICROPHONE, packet, length, HTPC_CHANNEL_MICROPHONE, 0);
        }
        if (tick % 10 == 0 && mediaOn[1]) sent[3] += sendMediaMessage(HTPC_PTYPE_CAMERA, front, frontLength + 1, HTPC_CHANNEL_CAMERA, ENET_PACKET_FLAG_UNRELIABLE_FRAGMENT);
        if (tick % 10 == 0 && mediaOn[2]) sent[4] += sendMediaMessage(HTPC_PTYPE_CAMERA, back, backLength + 1, HTPC_CHANNEL_CAMERA, ENET_PACKET_FLAG_UNRELIABLE_FRAGMENT);
        if (tick % 500 == 499) printf("sent accel=%ld gyro=%ld mic=%ld front=%ld back=%ld, video frames=%ld\n", sent[0], sent[1], sent[2], sent[3], sent[4], frames);
        next.tv_nsec += 10000000;
        if (next.tv_nsec >= 1000000000) { next.tv_nsec -= 1000000000; next.tv_sec++; }
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
    }
    LiStopConnection();
    printf("done\n");
    return 0;
}
