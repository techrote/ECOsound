/* Controlled fixture for the voice manager only. Not an evolved instrument. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#ifndef FIXTURE_SR
#define FIXTURE_SR 48000
#endif
typedef struct { double pitch,velocity; uint64_t frame; int released; } EcoState;
static double clip(double x,double lo,double hi){return x<lo?lo:x>hi?hi:x;}
size_t eco_state_size(void){return sizeof(EcoState);}
unsigned eco_abi_version(void){return 1;}
unsigned eco_sample_rate(void){return FIXTURE_SR;}
const char *eco_genome_id(void){return "controlled-fixture-not-evolved";}
int eco_init(EcoState *s,double pitch,double velocity){memset(s,0,sizeof(*s));s->pitch=pitch;s->velocity=velocity;return 0;}
int eco_note_off(EcoState *s){s->released=1;return 0;}
int eco_process(EcoState *s,double *out,size_t n){
    for(size_t k=0;k<n;k++){
        if(s->pitch==777 && s->frame==7)return -2; /* intentional DSP fault */
        double fade=fmin(1,(double)s->frame/16);
        out[k]=0.8*s->velocity*fade*sin(6.283185307179586*s->frame*s->pitch/FIXTURE_SR);
        s->frame++;
    }return 0;
}
