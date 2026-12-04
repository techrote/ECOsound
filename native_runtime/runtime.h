/* ECOsound detached native performance ABI v1, C11. */
#ifndef ECO_PERFORMANCE_H
#define ECO_PERFORMANCE_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
#if defined(_WIN32) && defined(ER_SHARED)
#define ER_API __declspec(dllexport)
#else
#define ER_API
#endif
typedef struct ErRuntime ErRuntime;
enum { ER_ON=1, ER_OFF, ER_SUSTAIN, ER_GAIN, ER_PAN, ER_VOICE_GAIN,
       ER_VOICE_PAN, ER_PANIC };
enum { ER_OK=0, ER_INVALID=-1, ER_FULL=-2, ER_ORDER=-3, ER_DSP=-4 };
#define ER_MAX_VOICES 32u
#define ER_MAX_EVENTS 256u
#define ER_MAX_BLOCK 1024u
ER_API unsigned er_abi(void);
ER_API unsigned er_rate(void);
ER_API const char *er_genome(void);
ER_API size_t er_voice_bytes(void);
ER_API ErRuntime *er_create(unsigned voices, unsigned release_ms);
ER_API void er_destroy(ErRuntime *r);
ER_API void er_reset(ErRuntime *r);
ER_API unsigned er_active(const ErRuntime *r);
ER_API uint64_t er_steals(const ErRuntime *r);
ER_API uint64_t er_frame(const ErRuntime *r);
/* Single owner thread: queue relative to current rendered frame, nondecreasing
   absolute target frame. Same-frame events follow submission order. ON uses
   pitch in Hz and value in [0,1]; gain in [0,1], pan in [-1,1], sustain 0/1.
   OFF matches note identity, not pitch. Unmatched OFF/control is a no-op.
   Queue full/order/invalid returns without changing queue or state. */
ER_API int er_enqueue(ErRuntime *r, unsigned delay, unsigned kind,
                      uint32_t id, double pitch, double value);
/* Interleaved stereo float32 output (float64 native instruments).
   No heap allocation, I/O or locking. Caller owns output and serialization.
   A DSP fault resets all voices/events, zeros the entire requested output and
   returns ER_DSP. Zero-length blocks leave state unchanged. */
ER_API int er_process(ErRuntime *r, float *stereo, size_t frames);
#ifdef __cplusplus
}
#endif
#endif
