#include <jni.h>
#include <android/log.h>
#include <errno.h>
#include <linux/usbdevice_fs.h>
#include <poll.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>

#define TAG "P2UVC"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, TAG, __VA_ARGS__)

#define NUM_URBS 16
#define MAX_PKTS_PER_URB 32
#define MAX_URB_BUF_BYTES 24576
#define MAX_ALTS 16

static const uint8_t YUY2_GUID[16] = {
    'Y', 'U', 'Y', '2', 0x00, 0x00, 0x10, 0x00,
    0x80, 0x00, 0x00, 0xaa, 0x00, 0x38, 0x9b, 0x71
};

typedef struct {
    int alt;
    uint8_t ep_addr;
    int pkt_size;
} AltInfo;

typedef struct {
    int vc_if;
    int vs_if;
    uint16_t bcd_uvc;
    int fmt_idx;
    int frame_idx;
    int width;
    int height;
    uint32_t frame_interval;
    AltInfo alts[MAX_ALTS];
    int n_alts;
} UvcDesc;

static atomic_int g_stop = 0;
static atomic_int g_running = 0;
static char g_status[256] = "idle";
static pthread_mutex_t g_status_mu = PTHREAD_MUTEX_INITIALIZER;

static void set_status(const char *msg) {
    pthread_mutex_lock(&g_status_mu);
    snprintf(g_status, sizeof(g_status), "%s", msg);
    pthread_mutex_unlock(&g_status_mu);
    LOGI("%s", msg);
}

static uint16_t le16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void put_le16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)((v >> 8) & 0xff);
}

static void put_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)((v >> 8) & 0xff);
    p[2] = (uint8_t)((v >> 16) & 0xff);
    p[3] = (uint8_t)((v >> 24) & 0xff);
}

static int64_t boottime_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_BOOTTIME, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
}

static int parse_descriptors(const uint8_t *d, int total_len, UvcDesc *out) {
    memset(out, 0, sizeof(*out));
    out->vc_if = -1;
    out->vs_if = -1;
    out->bcd_uvc = 0x0100;

    int cur_if = -1, cur_alt = 0, cur_class = 0, cur_sub = 0;
    int cur_fmt_idx = -1, cur_fmt_yuy2 = 0;
    int best_score = -1;

    int pos = 0;
    while (pos + 2 <= total_len) {
        int len = d[pos];
        if (len < 2 || pos + len > total_len) break;
        int type = d[pos + 1];

        if (type == 0x04 && len >= 9) { /* USB_DT_INTERFACE */
            cur_if = d[pos + 2];
            cur_alt = d[pos + 3];
            cur_class = d[pos + 5];
            cur_sub = d[pos + 6];
            if (cur_class == 14 && cur_sub == 1 && out->vc_if < 0) {
                out->vc_if = cur_if;
            } else if (cur_class == 14 && cur_sub == 2 && out->vs_if < 0) {
                out->vs_if = cur_if;
            }
        } else if (type == 0x24 && cur_class == 14 && cur_sub == 1 && len >= 5) {
            if (d[pos + 2] == 0x01) { /* VC_HEADER */
                out->bcd_uvc = le16(d + pos + 3);
            }
        } else if (type == 0x24 && cur_class == 14 && cur_sub == 2 && cur_if == out->vs_if) {
            uint8_t sub = d[pos + 2];
            if (sub == 0x04 && len >= 27) { /* VS_FORMAT_UNCOMPRESSED */
                cur_fmt_idx = d[pos + 3];
                cur_fmt_yuy2 = (memcmp(d + pos + 5, YUY2_GUID, 16) == 0);
                LOGI("UVC fmt %d yuy2=%d bpp=%d guid=%02x%02x%02x%02x",
                     cur_fmt_idx, cur_fmt_yuy2, d[pos + 21],
                     d[pos + 5], d[pos + 6], d[pos + 7], d[pos + 8]);
            } else if (sub == 0x05 && len >= 26 && cur_fmt_yuy2) { /* VS_FRAME_UNCOMPRESSED */
                int fidx = d[pos + 3];
                int w = le16(d + pos + 5);
                int h = le16(d + pos + 7);
                uint32_t iv = le32(d + pos + 21);
                LOGI("UVC frame fmt=%d idx=%d %dx%d interval=%u", cur_fmt_idx, fidx, w, h, iv);
                int score = -1;
                if (w == 256 && h == 384) score = 100;       /* preferred: image + 1/64 K temps */
                else if (w == 256 && h == 192) score = 50;   /* fallback: image only */
                else if (w > 0 && h > 0) score = 10;
                if (score > best_score) {
                    best_score = score;
                    out->fmt_idx = cur_fmt_idx;
                    out->frame_idx = fidx;
                    out->width = w;
                    out->height = h;
                    out->frame_interval = iv > 0 ? iv : 400000;
                }
            }
        } else if (type == 0x05 && cur_class == 14 && cur_sub == 2 && cur_if == out->vs_if && len >= 7) {
            uint8_t ep = d[pos + 2];
            uint8_t attr = d[pos + 3];
            uint16_t raw_mps = le16(d + pos + 4);
            int base = raw_mps & 0x07ff;
            int mult = 1 + ((raw_mps >> 11) & 0x03);
            int pkt = base * mult;
            if ((ep & 0x80) && (attr & 0x03) == 1 && cur_alt > 0 && out->n_alts < MAX_ALTS) {
                AltInfo *a = &out->alts[out->n_alts++];
                a->alt = cur_alt;
                a->ep_addr = ep;
                a->pkt_size = pkt;
                LOGI("UVC alt=%d ep=0x%02x raw_mps=0x%04x pkt=%d", cur_alt, ep, raw_mps, pkt);
            }
        }
        pos += len;
    }
    return (out->vs_if >= 0 && out->fmt_idx > 0 && out->frame_idx > 0 && out->n_alts > 0) ? 0 : -1;
}

static int uvc_ctrl(int fd, uint8_t req_type, uint8_t req, uint16_t val, uint16_t idx,
                    uint8_t *buf, uint16_t len) {
    struct usbdevfs_ctrltransfer ct;
    memset(&ct, 0, sizeof(ct));
    ct.bRequestType = req_type;
    ct.bRequest = req;
    ct.wValue = val;
    ct.wIndex = idx;
    ct.wLength = len;
    ct.timeout = 1000;
    ct.data = buf;
    return ioctl(fd, USBDEVFS_CONTROL, &ct);
}

static int uvc_set_alt(int fd, int iface, int alt) {
    struct usbdevfs_setinterface si;
    si.interface = iface;
    si.altsetting = alt;
    return ioctl(fd, USBDEVFS_SETINTERFACE, &si);
}

static int probe_commit(int fd, const UvcDesc *u, uint32_t *out_max_payload, uint32_t *out_max_frame) {
    int try_lens[2] = { u->bcd_uvc >= 0x0110 ? 34 : 26, u->bcd_uvc >= 0x0110 ? 26 : 34 };
    uint8_t ctrl[48];
    int chosen_len = -1;

    for (int t = 0; t < 2; t++) {
        int len = try_lens[t];
        memset(ctrl, 0, sizeof(ctrl));
        put_le16(ctrl + 0, 0x0001); /* bmHint: dwFrameInterval */
        ctrl[2] = (uint8_t)u->fmt_idx;
        ctrl[3] = (uint8_t)u->frame_idx;
        put_le32(ctrl + 4, u->frame_interval);

        int rc = uvc_ctrl(fd, 0x21, 0x01, 0x0100, (uint16_t)u->vs_if, ctrl, (uint16_t)len);
        if (rc < 0) {
            LOGW("VS_PROBE SET_CUR len=%d failed errno=%d (%s)", len, errno, strerror(errno));
            continue;
        }
        memset(ctrl, 0, sizeof(ctrl));
        rc = uvc_ctrl(fd, 0xA1, 0x81, 0x0100, (uint16_t)u->vs_if, ctrl, (uint16_t)len);
        if (rc < 0) {
            LOGW("VS_PROBE GET_CUR len=%d failed errno=%d (%s)", len, errno, strerror(errno));
            continue;
        }
        uint32_t max_frame = le32(ctrl + 18);
        uint32_t max_payload = le32(ctrl + 22);
        LOGI("VS_PROBE ok len=%d fmt=%d frm=%d iv=%u maxFrame=%u maxPayload=%u",
             len, ctrl[2], ctrl[3], le32(ctrl + 4), max_frame, max_payload);

        rc = uvc_ctrl(fd, 0x21, 0x01, 0x0200, (uint16_t)u->vs_if, ctrl, (uint16_t)len);
        if (rc < 0) {
            LOGW("VS_COMMIT SET_CUR len=%d failed errno=%d (%s)", len, errno, strerror(errno));
            continue;
        }
        *out_max_frame = max_frame;
        *out_max_payload = max_payload;
        chosen_len = len;
        break;
    }
    return chosen_len;
}

static int compare_alts(const void *a, const void *b) {
    const AltInfo *x = (const AltInfo *)a;
    const AltInfo *y = (const AltInfo *)b;
    return x->pkt_size - y->pkt_size;
}

JNIEXPORT void JNICALL
Java_io_github_randomglitch_pixelthermal_P2ProUvc_nativeStop(JNIEnv *env, jclass clazz) {
    (void)env; (void)clazz;
    atomic_store(&g_stop, 1);
}

JNIEXPORT jstring JNICALL
Java_io_github_randomglitch_pixelthermal_P2ProUvc_nativeGetStatus(JNIEnv *env, jclass clazz) {
    (void)clazz;
    pthread_mutex_lock(&g_status_mu);
    jstring s = (*env)->NewStringUTF(env, g_status);
    pthread_mutex_unlock(&g_status_mu);
    return s;
}

JNIEXPORT jint JNICALL
Java_io_github_randomglitch_pixelthermal_P2ProUvc_nativeRun(
        JNIEnv *env, jclass clazz, jint fd, jbyteArray raw_desc_arr,
        jobject frame_buf_obj, jobject callback_obj) {
    (void)clazz;
    if (atomic_exchange(&g_running, 1) != 0) {
        set_status("already running");
        return -1;
    }
    atomic_store(&g_stop, 0);

    jsize desc_len = (*env)->GetArrayLength(env, raw_desc_arr);
    jbyte *desc_bytes = (*env)->GetByteArrayElements(env, raw_desc_arr, NULL);
    UvcDesc u;
    int parse_rc = parse_descriptors((const uint8_t *)desc_bytes, (int)desc_len, &u);
    (*env)->ReleaseByteArrayElements(env, raw_desc_arr, desc_bytes, JNI_ABORT);
    if (parse_rc != 0) {
        set_status("failed to parse UVC descriptors");
        atomic_store(&g_running, 0);
        return -2;
    }

    uint8_t *out_buf = (uint8_t *)(*env)->GetDirectBufferAddress(env, frame_buf_obj);
    jlong out_cap = (*env)->GetDirectBufferCapacity(env, frame_buf_obj);
    size_t expected = (size_t)u.width * (size_t)u.height * 2u;
    if (!out_buf || (size_t)out_cap < expected) {
        set_status("frame buffer too small");
        atomic_store(&g_running, 0);
        return -3;
    }

    jclass cb_cls = (*env)->GetObjectClass(env, callback_obj);
    jmethodID on_frame = (*env)->GetMethodID(env, cb_cls, "onFrame", "(IIJ)V");
    if (!on_frame) {
        set_status("missing onFrame callback");
        atomic_store(&g_running, 0);
        return -4;
    }

    /* Reset streaming interface to alt 0 before probing */
    uvc_set_alt(fd, u.vs_if, 0);

    uint32_t max_payload = 0, max_frame = 0;
    if (probe_commit(fd, &u, &max_payload, &max_frame) < 0) {
        set_status("UVC probe/commit failed");
        atomic_store(&g_running, 0);
        return -5;
    }

    /* Build candidate list: alts >= max_payload ascending, then smaller alts descending (never jump straight to tiny pkt=512). */
    AltInfo sorted[MAX_ALTS];
    memcpy(sorted, u.alts, (size_t)u.n_alts * sizeof(AltInfo));
    qsort(sorted, (size_t)u.n_alts, sizeof(AltInfo), compare_alts);

    int order[MAX_ALTS];
    int n_order = 0;
    for (int i = 0; i < u.n_alts; i++) {
        if ((uint32_t)sorted[i].pkt_size >= max_payload && sorted[i].pkt_size <= 3072) {
            order[n_order++] = i;
        }
    }
    for (int i = u.n_alts - 1; i >= 0; i--) {
        if (sorted[i].pkt_size <= 3072 && (uint32_t)sorted[i].pkt_size < max_payload && sorted[i].pkt_size >= 512) {
            order[n_order++] = i;
        }
    }
    if (n_order == 0) {
        for (int i = u.n_alts - 1; i >= 0; i--) order[n_order++] = i;
    }

    struct usbdevfs_urb *urbs[NUM_URBS];
    uint8_t *urb_bufs[NUM_URBS];
    memset(urbs, 0, sizeof(urbs));
    memset(urb_bufs, 0, sizeof(urb_bufs));

    int active_alt = -1, active_pkt = 0, active_pkts_per_urb = 0;
    uint8_t active_ep = 0;
    int submitted = 0;

    /* Try preferred alt order, and if ENOMEM hits also retry with fewer packets per URB */
    for (int oi = 0; oi < n_order && submitted == 0; oi++) {
        int idx = order[oi];
        int alt = sorted[idx].alt;
        int pkt = sorted[idx].pkt_size;
        uint8_t ep = sorted[idx].ep_addr;
        if (uvc_set_alt(fd, u.vs_if, alt) < 0) {
            LOGW("SETINTERFACE alt=%d pkt=%d failed errno=%d", alt, pkt, errno);
            continue;
        }
        int ppu_max = MAX_URB_BUF_BYTES / pkt;
        if (ppu_max > MAX_PKTS_PER_URB) ppu_max = MAX_PKTS_PER_URB;
        if (ppu_max < 1) ppu_max = 1;
        int ppu_tries[2] = { ppu_max, ppu_max > 8 ? 8 : (ppu_max > 4 ? 4 : 1) };
        int n_tries = (ppu_tries[1] < ppu_tries[0]) ? 2 : 1;

        for (int ti = 0; ti < n_tries && submitted == 0; ti++) {
            int ppu = ppu_tries[ti];
            size_t urb_alloc = sizeof(struct usbdevfs_urb) + (size_t)ppu * sizeof(struct usbdevfs_iso_packet_desc);
            size_t buf_len = (size_t)ppu * (size_t)pkt;
            int ok = 1;
            for (int i = 0; i < NUM_URBS; i++) {
                urbs[i] = (struct usbdevfs_urb *)calloc(1, urb_alloc);
                urb_bufs[i] = (uint8_t *)malloc(buf_len);
                if (!urbs[i] || !urb_bufs[i]) { ok = 0; break; }
                urbs[i]->type = USBDEVFS_URB_TYPE_ISO;
                urbs[i]->endpoint = ep;
                urbs[i]->flags = USBDEVFS_URB_ISO_ASAP;
                urbs[i]->buffer = urb_bufs[i];
                urbs[i]->buffer_length = (int)buf_len;
                urbs[i]->number_of_packets = ppu;
                for (int p = 0; p < ppu; p++) {
                    urbs[i]->iso_frame_desc[p].length = (unsigned int)pkt;
                }
                if (ioctl(fd, USBDEVFS_SUBMITURB, urbs[i]) < 0) {
                    LOGW("SUBMITURB alt=%d pkt=%d ppu=%d buf=%zu urb=%d failed errno=%d (%s)",
                         alt, pkt, ppu, buf_len, i, errno, strerror(errno));
                    ok = 0;
                    break;
                }
                submitted++;
            }
            if (ok && submitted == NUM_URBS) {
                active_alt = alt;
                active_pkt = pkt;
                active_pkts_per_urb = ppu;
                active_ep = ep;
                break;
            }
            /* Clean up failed attempt */
            for (int i = 0; i < submitted; i++) ioctl(fd, USBDEVFS_DISCARDURB, urbs[i]);
            void *tmp = NULL;
            for (int i = 0; i < 64 && ioctl(fd, USBDEVFS_REAPURBNDELAY, &tmp) == 0; i++) {}
            for (int i = 0; i < NUM_URBS; i++) {
                free(urbs[i]); urbs[i] = NULL;
                free(urb_bufs[i]); urb_bufs[i] = NULL;
            }
            submitted = 0;
        }
    }

    if (submitted == 0) {
        set_status("failed to submit isochronous URBs");
        uvc_set_alt(fd, u.vs_if, 0);
        atomic_store(&g_running, 0);
        return -6;
    }

    uint8_t *accum = (uint8_t *)malloc(expected);
    if (!accum) {
        for (int i = 0; i < NUM_URBS; i++) ioctl(fd, USBDEVFS_DISCARDURB, urbs[i]);
        uvc_set_alt(fd, u.vs_if, 0);
        atomic_store(&g_running, 0);
        return -7;
    }

    char msg[256];
    snprintf(msg, sizeof(msg), "streaming %dx%d fmt=%d frm=%d alt=%d pkt=%d ppu=%d ep=0x%02x maxPay=%u",
             u.width, u.height, u.fmt_idx, u.frame_idx, active_alt, active_pkt, active_pkts_per_urb, active_ep, max_payload);
    set_status(msg);

    size_t fpos = 0;
    int cur_fid = -1;
    int synced = 0;
    int bad_frame = 0;
    int delivered = 0;
    long frames = 0, errs = 0, short_frames = 0, diag_logged = 0;
    int64_t last_stat_ns = boottime_ns();

    struct pollfd pfd;
    pfd.fd = fd;
    pfd.events = POLLOUT; /* usbdevfs signals completed URBs with POLLOUT */

    while (!atomic_load(&g_stop)) {
        int pr = poll(&pfd, 1, 50);
        if (pr < 0) {
            if (errno == EINTR) continue;
            LOGE("poll error errno=%d (%s)", errno, strerror(errno));
            break;
        }
        if (pr == 0) continue;
        if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
            LOGW("USB device disconnected (revents=0x%x)", pfd.revents);
            break;
        }

        struct usbdevfs_urb *reaped = NULL;
        while (ioctl(fd, USBDEVFS_REAPURBNDELAY, &reaped) == 0 && reaped != NULL) {
            if (reaped->status == 0) {
                uint8_t *base = (uint8_t *)reaped->buffer;
                for (int p = 0; p < reaped->number_of_packets; p++) {
                    struct usbdevfs_iso_packet_desc *pd = &reaped->iso_frame_desc[p];
                    uint8_t *pkt = base + (size_t)p * (size_t)active_pkt;
                    if (pd->status != 0) {
                        if ((int)pd->status != -EXDEV && (int)pd->status != -ENOENT) errs++;
                        continue;
                    }
                    unsigned int alen = pd->actual_length;
                    if (alen < 2) continue;
                    unsigned int hlen = pkt[0];
                    uint8_t hinfo = pkt[1];
                    if (hlen < 2 || hlen > alen || hlen > 12) continue;

                    int fid = hinfo & 0x01;
                    int eof = (hinfo & 0x02) != 0;
                    int err = (hinfo & 0x40) != 0;

                    if (fid != cur_fid) {
                        /* Deliver completed frame if EOF wasn't flagged */
                        if (synced && !bad_frame && !delivered && fpos == expected) {
                            memcpy(out_buf, accum, expected);
                            int64_t ts = boottime_ns();
                            (*env)->CallVoidMethod(env, callback_obj, on_frame, u.width, u.height, (jlong)ts);
                            if ((*env)->ExceptionCheck(env)) { (*env)->ExceptionClear(env); atomic_store(&g_stop, 1); }
                            frames++;
                        } else if (synced && !delivered && fpos > 0 && fpos < expected) {
                            short_frames++;
                            if (diag_logged < 5) {
                                LOGW("short frame fpos=%zu/%zu bad=%d fid=%d->%d", fpos, expected, bad_frame, cur_fid, fid);
                                diag_logged++;
                            }
                        }
                        cur_fid = fid;
                        fpos = 0;
                        bad_frame = 0;
                        delivered = 0;
                        synced = 1;
                    }
                    if (!synced || bad_frame || delivered) continue;
                    if (err) { bad_frame = 1; errs++; continue; }

                    unsigned int plen = alen - hlen;
                    if (plen > 0) {
                        size_t copy = plen;
                        if (fpos + copy > expected) copy = expected - fpos;
                        memcpy(accum + fpos, pkt + hlen, copy);
                        fpos += copy;
                    }
                    if (eof && fpos == expected) {
                        memcpy(out_buf, accum, expected);
                        int64_t ts = boottime_ns();
                        (*env)->CallVoidMethod(env, callback_obj, on_frame, u.width, u.height, (jlong)ts);
                        if ((*env)->ExceptionCheck(env)) { (*env)->ExceptionClear(env); atomic_store(&g_stop, 1); }
                        frames++;
                        delivered = 1;
                    }
                }
            } else if (reaped->status != -ESHUTDOWN && reaped->status != -ENOENT) {
                errs++;
            }

            if (!atomic_load(&g_stop)) {
                reaped->status = 0;
                for (int p = 0; p < reaped->number_of_packets; p++) {
                    reaped->iso_frame_desc[p].length = (unsigned int)active_pkt;
                    reaped->iso_frame_desc[p].actual_length = 0;
                    reaped->iso_frame_desc[p].status = 0;
                }
                if (ioctl(fd, USBDEVFS_SUBMITURB, reaped) < 0) {
                    LOGE("resubmit failed errno=%d (%s)", errno, strerror(errno));
                    atomic_store(&g_stop, 1);
                }
            }
        }

        int64_t now = boottime_ns();
        if (now - last_stat_ns >= 1000000000LL) {
            snprintf(msg, sizeof(msg), "ok %dx%d alt=%d pkt=%d frames=%ld short=%ld err=%ld",
                     u.width, u.height, active_alt, active_pkt, frames, short_frames, errs);
            set_status(msg);
            last_stat_ns = now;
        }
    }

    LOGI("exiting loop stop=%d revents=0x%x frames=%ld short=%ld err=%ld",
         atomic_load(&g_stop), pfd.revents, frames, short_frames, errs);
    for (int i = 0; i < NUM_URBS; i++) {
        if (urbs[i]) ioctl(fd, USBDEVFS_DISCARDURB, urbs[i]);
    }
    struct usbdevfs_urb *reaped = NULL;
    int reaped_cnt = 0;
    for (int i = 0; i < 64 && reaped_cnt < NUM_URBS; i++) {
        if (ioctl(fd, USBDEVFS_REAPURBNDELAY, &reaped) < 0) {
            if (errno == EAGAIN) { struct pollfd d = { fd, POLLOUT, 0 }; poll(&d, 1, 5); continue; }
            break;
        }
        reaped_cnt++;
    }
    uvc_set_alt(fd, u.vs_if, 0);
    for (int i = 0; i < NUM_URBS; i++) {
        free(urbs[i]);
        free(urb_bufs[i]);
    }
    free(accum);

    snprintf(msg, sizeof(msg), "stopped frames=%ld short=%ld err=%ld", frames, short_frames, errs);
    set_status(msg);
    atomic_store(&g_running, 0);
    return 0;
}
