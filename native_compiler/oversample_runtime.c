/* Opt-in oversampling. The preceding raw instrument operates at ECO_RAW_SR.
 * Finite rendering uses a centered FIR, streaming uses a causal FIR. */
#define ECO_SR @RATE@
#define ECO_FACTOR @FACTOR@
#define ECO_HALF (10*ECO_FACTOR)
#define ECO_TAPS (2*ECO_HALF+1)
#define ECO_RING (ECO_TAPS+ECO_FACTOR)
static const double eco_fir[ECO_TAPS]={@TAPS@};
typedef struct {
    raw_EcoState raw;
    double ring[ECO_RING];
    uint64_t produced,frame,end;
    int active;
} EcoState;
size_t eco_state_size(void){return sizeof(EcoState);}
size_t eco_state_alignment(void){return _Alignof(EcoState);}
unsigned eco_sample_rate(void){return ECO_SR;}
unsigned eco_abi_version(void){return 1;}
const char *eco_genome_id(void){return "@ID@";}
unsigned eco_oversample_factor(void){return ECO_FACTOR;}
unsigned eco_stream_latency_frames(void){return ECO_HALF/ECO_FACTOR;}
int eco_init(EcoState*s,double pitch,double velocity){
    if(!s)return -1;
    memset(s,0,sizeof(*s));
    if(raw_eco_init(&s->raw,pitch,velocity))return -1;
    s->active=1;return 0;
}
int eco_note_off(EcoState*s){
    if(!s||!s->active)return -1;
    if(s->end)return 0;
    return raw_eco_note_off(&s->raw);
}
int eco_set_render(EcoState*s,double gate,uint64_t end){
    if(!s||!s->active||s->frame||!end||end>30*ECO_SR||!isfinite(gate)||gate<0||gate>(double)end/ECO_SR+0.5/ECO_SR)return -1;
    /* Raw gate is an exact time, not quantized to the internal sample grid. */
    if(raw_eco_set_render(&s->raw,fmin(gate,(double)end/ECO_SR),end*ECO_FACTOR))return -1;
    s->raw.gate=gate;s->end=end;return 0;
}
void eco_panic(EcoState*s){if(s)memset(s,0,sizeof(*s));}
static int eco_produce(EcoState*s,uint64_t target){
    while(s->produced<=target){
        double x[ECO_TAPS+ECO_FACTOR];size_t n=(size_t)(target-s->produced+1);
        if(n>sizeof(x)/sizeof(x[0]))return -2;
        if(raw_eco_process(&s->raw,x,n))return -2;
        for(size_t i=0;i<n;i++){s->ring[s->produced%ECO_RING]=x[i];s->produced++;}
    }return 0;
}
static int eco_decimate(EcoState*s,double*out){
    uint64_t base=s->frame*ECO_FACTOR, right=s->end?base+ECO_HALF:base;
    uint64_t target=s->end?right:base+ECO_FACTOR-1;
    if(eco_produce(s,target))return -2;
    double y=0;
    for(unsigned k=0;k<ECO_TAPS;k++){
        if(right>=k){uint64_t i=right-k;y+=eco_fir[k]*s->ring[i%ECO_RING];}
    }
    y=clip(y,-0.98,0.98);
    uint64_t edge=(uint64_t)nearbyint(0.003*ECO_SR);
    if(s->end&&edge>s->end/4)edge=s->end/4;
    if(edge>1&&s->frame<edge)y*=(double)s->frame/(double)(edge-1);
    if(s->end&&edge>1&&s->frame>=s->end-edge)y*=(double)(s->end-1-s->frame)/(double)(edge-1);
    if(!isfinite(y))return -2;
    *out=y;s->frame++;return 0;
}
int eco_process(EcoState*s,double*out,size_t count){
    if(!s||(!out&&count)||count>ECO_MAX_BLOCK)return -1;
    for(size_t k=0;k<count;k++){
        if(!s->active||(s->end&&s->frame>=s->end)){out[k]=0;continue;}
        if(s->frame>=(ECO_MAX_FRAMES-ECO_HALF)/ECO_FACTOR||eco_decimate(s,&out[k])){
            eco_panic(s);for(;k<count;k++)out[k]=0;return -2;
        }
    }return 0;
}
