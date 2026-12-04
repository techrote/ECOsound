/* Compile once per generated instrument: -I <export dir> runtime.c.
   No change to the compiler or the pinned historical numerical semantics. */
#include "runtime.h"
#include "instrument.c"
#include <stdlib.h>

typedef struct {
    uint64_t at;
    uint32_t id;
    unsigned kind;
    double pitch,value;
} Event;
typedef struct {
    EcoState *state;
    uint32_t id;
    uint64_t born;
    unsigned used,held,released,remaining,tail;
    double gain,gain_target,pan,pan_target,last_l,last_r,tail_l,tail_r;
} Voice;
struct ErRuntime {
    unsigned limit,release,sustain,head,count;
    uint64_t frame,steals;
    double gain,gain_target,pan,pan_target,smooth;
    Voice voices[ER_MAX_VOICES];
    Event queue[ER_MAX_EVENTS];
    double scratch[ER_MAX_BLOCK],mix[ER_MAX_BLOCK*2];
};

unsigned er_abi(void){return 1;}
unsigned er_rate(void){return eco_sample_rate();}
const char *er_genome(void){return eco_genome_id();}
size_t er_voice_bytes(void){return eco_state_size();}
ErRuntime *er_create(unsigned voices,unsigned release_ms){
    if(!voices||voices>ER_MAX_VOICES||!release_ms||release_ms>10000||
       eco_abi_version()!=1||eco_state_size()>((size_t)64*1024*1024)/voices)return NULL;
    ErRuntime *r=calloc(1,sizeof(*r));
    if(!r)return NULL;
    r->limit=voices;
    r->release=(unsigned)((uint64_t)eco_sample_rate()*release_ms/1000);
    r->smooth=1-exp(-1.0/(.005*eco_sample_rate()));
    for(unsigned i=0;i<voices;i++){
        r->voices[i].state=calloc(1,eco_state_size());
        if(!r->voices[i].state){er_destroy(r);return NULL;}
    }
    er_reset(r);return r;
}
void er_destroy(ErRuntime *r){
    if(r){for(unsigned i=0;i<r->limit;i++)free(r->voices[i].state);free(r);}
}
static void clear_voices(ErRuntime *r){
    for(unsigned i=0;i<r->limit;i++){
        EcoState *state=r->voices[i].state;
        memset(&r->voices[i],0,sizeof(Voice));
        r->voices[i].state=state;
    }
    r->sustain=0;
}
void er_reset(ErRuntime *r){
    if(!r)return;
    clear_voices(r);
    r->head=r->count=0;r->frame=r->steals=0;
    r->gain=r->gain_target=1;r->pan=r->pan_target=0;
}
unsigned er_active(const ErRuntime *r){
    unsigned n=0;if(r)for(unsigned i=0;i<r->limit;i++)n+=r->voices[i].used!=0;return n;
}
uint64_t er_steals(const ErRuntime *r){return r?r->steals:0;}
uint64_t er_frame(const ErRuntime *r){return r?r->frame:0;}
int er_enqueue(ErRuntime *r,unsigned delay,unsigned kind,uint32_t id,double pitch,double value){
    if(!r||kind<ER_ON||kind>ER_PANIC||!isfinite(value)||!isfinite(pitch)||
       UINT64_MAX-r->frame<delay)return ER_INVALID;
    if(kind==ER_ON&&(pitch<16||pitch>8000||value<0||value>1))return ER_INVALID;
    if((kind==ER_GAIN||kind==ER_VOICE_GAIN)&&(value<0||value>1))return ER_INVALID;
    if((kind==ER_PAN||kind==ER_VOICE_PAN)&&(value< -1||value>1))return ER_INVALID;
    if(kind==ER_SUSTAIN&&value!=0&&value!=1)return ER_INVALID;
    if(r->count==ER_MAX_EVENTS)return ER_FULL;
    uint64_t at=r->frame+delay;
    if(r->count&&at<r->queue[(r->head+r->count-1)%ER_MAX_EVENTS].at)return ER_ORDER;
    r->queue[(r->head+r->count)%ER_MAX_EVENTS]=(Event){at,id,kind,pitch,value};
    r->count++;return ER_OK;
}
static Voice *find_voice(ErRuntime *r,uint32_t id){
    for(unsigned i=0;i<r->limit;i++)if(r->voices[i].used&&r->voices[i].id==id)return &r->voices[i];
    return NULL;
}
static Voice *choose_voice(ErRuntime *r){
    Voice *best=NULL;
    for(unsigned i=0;i<r->limit;i++){
        Voice *v=&r->voices[i];
        if(!v->used&&!v->tail)return v;
        if(!best||(!v->used&&best->used)||
           (v->used==best->used&&(v->released>best->released||
           (v->released==best->released&&v->born<best->born))))best=v;
    }
    return best;
}
static void release_voice(ErRuntime *r,Voice *v){
    if(!v->released){eco_note_off(v->state);v->released=1;v->remaining=r->release;}
}
static int apply(ErRuntime *r,Event e){
    Voice *v=find_voice(r,e.id);
    switch(e.kind){
    case ER_ON:{
        if(e.value==0){if(v){v->held=0;if(!r->sustain)release_voice(r,v);}break;}
        if(!v)v=choose_voice(r);
        if(v->used&&v->id!=e.id)r->steals++;
        EcoState *state=v->state;
        double l=v->last_l,rr=v->last_r;
        unsigned tail=(v->used||v->tail)?eco_sample_rate()/200:0;
        memset(v,0,sizeof(*v));v->state=state;
        if(eco_init(v->state,e.pitch,e.value)!=0)return ER_DSP;
        v->used=v->held=1;v->id=e.id;v->born=e.at;
        v->gain=v->gain_target=1;v->tail=tail;v->tail_l=l;v->tail_r=rr;
        break;
    }
    case ER_OFF:if(v){v->held=0;if(!r->sustain)release_voice(r,v);}break;
    case ER_SUSTAIN:
        r->sustain=(unsigned)e.value;
        if(!r->sustain)for(unsigned i=0;i<r->limit;i++)
            if(r->voices[i].used&&!r->voices[i].held)release_voice(r,&r->voices[i]);
        break;
    case ER_GAIN:r->gain_target=e.value;break;
    case ER_PAN:r->pan_target=e.value;break;
    case ER_VOICE_GAIN:if(v)v->gain_target=e.value;break;
    case ER_VOICE_PAN:if(v)v->pan_target=e.value;break;
    case ER_PANIC:clear_voices(r);break;
    default:return ER_INVALID;
    }
    return ER_OK;
}
static int span(ErRuntime *r,float *out,size_t count){
    memset(r->mix,0,count*2*sizeof(double));
    for(unsigned i=0;i<r->limit;i++){
        Voice *v=&r->voices[i];
        if(!v->used&&!v->tail)continue;
        size_t n=v->used?count:0;
        if(v->released&&v->remaining<n)n=v->remaining;
        if(n&&eco_process(v->state,r->scratch,n)!=0)return ER_DSP;
        for(size_t k=0;k<count;k++){
            double l=0,rr=0;
            if(k<n){
                v->gain+=r->smooth*(v->gain_target-v->gain);
                v->pan+=r->smooth*(v->pan_target-v->pan);
                double x=r->scratch[k]*v->gain;
                if(v->released){x*= (double)v->remaining/r->release;v->remaining--;}
                l=x*(1-v->pan)*.5;rr=x*(1+v->pan)*.5;
            }
            if(v->tail){
                double t=(double)v->tail/(eco_sample_rate()/200);
                l+=v->tail_l*t;rr+=v->tail_r*t;v->tail--;
            }
            v->last_l=l;v->last_r=rr;
            r->mix[2*k]+=l;r->mix[2*k+1]+=rr;
        }
        if(v->released&&!v->remaining)v->used=0;
    }
    for(size_t k=0;k<count;k++){
        r->gain+=r->smooth*(r->gain_target-r->gain);
        r->pan+=r->smooth*(r->pan_target-r->pan);
        double g=r->gain/r->limit;
        double l=r->mix[2*k]*g*(1-fmax(0,r->pan));
        double rr=r->mix[2*k+1]*g*(1+fmin(0,r->pan));
        out[2*k]=(float)clip(l,-1,1);out[2*k+1]=(float)clip(rr,-1,1);
    }
    return ER_OK;
}
int er_process(ErRuntime *r,float *out,size_t frames){
    if(!r||(!out&&frames)||frames>ER_MAX_BLOCK||UINT64_MAX-r->frame<frames)return ER_INVALID;
    size_t done=0;
    while(done<frames){
        while(r->count&&r->queue[r->head].at==r->frame){
            Event e=r->queue[r->head];r->head=(r->head+1)%ER_MAX_EVENTS;r->count--;
            if(apply(r,e)!=ER_OK)goto fault;
        }
        size_t n=frames-done;
        if(r->count&&r->queue[r->head].at-r->frame<n)n=(size_t)(r->queue[r->head].at-r->frame);
        if(span(r,out+2*done,n)!=ER_OK)goto fault;
        done+=n;r->frame+=n;
    }
    return ER_OK;
fault:
    /* Preserve the rendered stream clock; discard pending events and voices. */
    clear_voices(r);r->head=r->count=0;r->frame+=frames-done;
    memset(out,0,frames*2*sizeof(float));return ER_DSP;
}
