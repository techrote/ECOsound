/* ECOsound native compiler v0.1; generated C11, no Python runtime. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define ECO_PI 3.14159265358979323846264338327950288
#define ECO_SR @SR@
#define ECO_MAX_BLOCK 1024
#define ECO_ABI 1
#define ECO_MAX_FRAMES UINT64_C(1099511627776)
typedef struct {
    double sum,z1,z2,c0,c1,c2,a1,a2,hold;
    uint64_t last,next,event;
    size_t len;
} EcoNode;
typedef struct {
    double pitch,velocity,gate,dc,pole;
    uint64_t frame,end;
    int active;
    EcoNode n[@NODES@];
@RINGS@
} EcoState;
static double clip(double x,double lo,double hi) {return x<lo?lo:x>hi?hi:x;}
static double frac(double x){return x-floor(x);}
static double blep(double p,double dt){
    double u;dt=fmax(dt,1e-12);
    if(p>1-dt){u=(p-1)/dt;return u*u+2*u+1;}
    if(p<dt){u=p/dt;return 2*u-u*u-1;}
    return 0;
}
static double osc(EcoNode *n,uint64_t i,double base,double mod,double depth,double initial,int moving,int through,int wave,double width){
    double dt=clip(base*(moving?1+depth*mod:1),through?-0.45*ECO_SR:0,0.45*ECO_SR)/ECO_SR;
    double p=frac(initial+(moving?n->sum:(double)i*dt));
    if(moving)n->sum+=dt;
    if(wave==0)return sin(2*ECO_PI*p);
    if(wave==1)return 2*p-1-blep(p,dt);
    if(wave==2)return (p<width?1.0:-1.0)+blep(p,dt)-blep(frac(p-width),dt);
    int count=(int)(0.45*ECO_SR/fmax(fabs(dt)*ECO_SR,1));
    if(count>31)count=31;if(count<1)count=1;
    double y=0;for(int h=1;h<=count;h+=2)y+=(((h-1)/2)%2?-1.0:1.0)/(h*h)*sin(2*ECO_PI*h*p);
    return 8/(ECO_PI*ECO_PI)*y;
}
static double env_on(double t,double a,double d,double sustain,double curve){
    return t<a?pow(clip(t/a,0,1),curve):sustain+(1-sustain)*pow(clip(1-(t-a)/d,0,1),curve);
}
static double envelope(double t,double gate,double a,double d,double sustain,double release,double curve){
    return t<gate?env_on(t,a,d,sustain,curve):env_on(gate,a,d,sustain,curve)*pow(clip(1-(t-gate)/release,0,1),curve);
}
static void filter_init(EcoNode *n,double cutoff,double q,int mode){
    double w=2*ECO_PI*clip(cutoff,5,0.45*ECO_SR)/ECO_SR,c=cos(w),alpha=sin(w)/(2*q),a=1+alpha;
    double b0=mode==0?(1-c)/2:mode==1?(1+c)/2:alpha;
    n->c0=b0/a;n->c1=(mode==0?1-c:mode==1?-(1+c):0)/a;
    n->c2=(mode==2?-b0:b0)/a;n->a1=-2*c/a;n->a2=(1-alpha)/a;
}
static void resonator_init(EcoNode *n,double f,double decay){
    double r=exp(-log(1000.0)/(decay*ECO_SR));
    n->c0=1-r;n->c1=0;n->c2=-(1-r);
    n->a1=-2*r*cos(2*ECO_PI*clip(f,10,0.45*ECO_SR)/ECO_SR);n->a2=r*r;
}
static double biquad(EcoNode *n,double x){
    double y=n->c0*x+n->z1;
    n->z1=(n->c1*x-n->a1*y)+n->z2;
    n->z2=n->c2*x-n->a2*y;return y;
}
static double slew(EcoNode *n,double x){
    double y=n->c0*x+n->z1;n->z1=n->a1*y;return y;
}
static double delay_sample(double *r,size_t cap,uint64_t i,double x,double seconds){
    r[i%cap]=x;
    double pos=(double)i-clip(seconds,1.0/ECO_SR,0.5)*ECO_SR;
    if(pos<0)return 0;
    uint64_t k=(uint64_t)floor(pos);double f=pos-(double)k;
    double a=r[k%cap];return f==0?a:a+f*(r[(k+1)%cap]-a);
}
static double comb_sample(double *r,size_t len,uint64_t i,double x,double g){
    size_t j=(size_t)(i%len);double y=x+g*r[j];r[j]=y;return y;
}
static double allpass_sample(double *xbuf,double *ybuf,size_t len,uint64_t i,double x,double g){
    size_t j=(size_t)(i%len);double y=(xbuf[j]-g*x)+g*ybuf[j];xbuf[j]=x;ybuf[j]=y;return y;
}
static double impulse(EcoNode *n,uint64_t i,double rate,unsigned width){
    if(i==n->next){n->last=i;n->event++;
        double next=rate==0?INFINITY:nearbyint((double)n->event*(1/rate)*ECO_SR);
        n->next=isfinite(next)&&next<(double)ECO_MAX_FRAMES?(uint64_t)next:UINT64_MAX;}
    return i-n->last<width?1/sqrt((double)width):0;
}
static double chaos(EcoNode *n,double t,double rate,double r){
    uint64_t bucket=(uint64_t)floor(t*rate);
    if(bucket!=n->last){n->hold=(r*n->hold)*(1-n->hold);n->last=bucket;}
    return 2*n->hold-1;
}
size_t eco_state_size(void){return sizeof(EcoState);}
size_t eco_state_alignment(void){return _Alignof(EcoState);}
unsigned eco_sample_rate(void){return ECO_SR;}
unsigned eco_abi_version(void){return ECO_ABI;}
const char *eco_genome_id(void){return "@ID@";}
int eco_init(EcoState *s,double pitch,double velocity){
    if(!s||!isfinite(pitch)||pitch<16||pitch>8000||!isfinite(velocity)||velocity<0||velocity>1)return -1;
    memset(s,0,sizeof(*s));s->pitch=pitch;s->velocity=velocity;s->gate=INFINITY;s->active=1;
    s->pole=exp(-2*ECO_PI*12/ECO_SR);
@INIT@
    return 0;
}
int eco_note_off(EcoState *s){
    if(!s||!s->active)return -1;
    if(!isfinite(s->gate))s->gate=(double)s->frame/ECO_SR;
    return 0;
}
/* Optional finite-render contract. Must be called before the first sample.
   gate is in seconds; end is exact number of output frames. */
int eco_set_render(EcoState *s,double gate,uint64_t end){
    if(!s||!s->active||s->frame||!isfinite(gate)||gate<0||end==0||end>30*ECO_SR||gate>(double)end/ECO_SR+0.5/ECO_SR)return -1;
    s->gate=gate;s->end=end;return 0;
}
void eco_panic(EcoState *s){if(s)memset(s,0,sizeof(*s));}
static int tick(EcoState *s,double *out){
    uint64_t i=s->frame;double t=(double)i/ECO_SR;
@TICK@
    double raw=v@OUTPUT@*@GAIN@*s->velocity;
    double b=(1+s->pole)/2,y=b*raw+s->dc;
    s->dc=-b*raw+s->pole*y;
    double mag=fabs(y);
    if(mag>0.75)y=copysign(0.75+0.23*tanh((mag-0.75)/0.23),y);
    y=clip(y,-0.98,0.98);
    uint64_t edge=(uint64_t)nearbyint(0.003*ECO_SR);
    if(s->end&&edge>s->end/4)edge=s->end/4;
    if(edge>1&&i<edge)y*=(double)i/(double)(edge-1);
    if(s->end&&edge>1&&i>=s->end-edge)y*=(double)(s->end-1-i)/(double)(edge-1);
    if(!isfinite(y))return -2;
    *out=y;s->frame++;return 0;
}
/* Single owner thread. Caller provides aligned, initialized state and output.
   No allocations, blocking I/O, or graph dispatch in the processing path. */
int eco_process(EcoState *s,double *out,size_t count){
    if(!s||(!out&&count)||count>ECO_MAX_BLOCK)return -1;
    for(size_t k=0;k<count;k++){
        if(!s->active||(s->end&&s->frame>=s->end)){out[k]=0;continue;}
        if(s->frame>=ECO_MAX_FRAMES||tick(s,&out[k])){
            eco_panic(s);for(;k<count;k++)out[k]=0;return -2;
        }
    }return 0;
}
#ifdef ECO_RUNNER
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <time.h>
static int put16(FILE *f,unsigned n){return fputc(n&255,f)==EOF||fputc((n>>8)&255,f)==EOF;}
static int put32(FILE *f,uint32_t n){return put16(f,n&65535)||put16(f,n>>16);}
static int tag(FILE *f,const char *s){return fwrite(s,1,4,f)!=4;}
static int header(FILE *f,uint32_t frames){
    return tag(f,"RIFF")||put32(f,36+frames*2)||tag(f,"WAVE")||tag(f,"fmt ")||put32(f,16)||put16(f,1)||put16(f,1)||put32(f,ECO_SR)||put32(f,2*ECO_SR)||put16(f,2)||put16(f,16)||tag(f,"data")||put32(f,frames*2);
}
static int number(const char *s,double *v){char *end;errno=0;*v=strtod(s,&end);return errno||end==s||*end||!isfinite(*v);}
int main(int argc,char **argv){
    if(argc==2&&!strcmp(argv[1],"--describe")){
        printf("{\"state_bytes\":%zu,\"alignment\":%zu,\"sample_rate\":%u,\"abi\":%u,\"genome_id\":\"%s\"}\n",eco_state_size(),eco_state_alignment(),eco_sample_rate(),eco_abi_version(),eco_genome_id());return 0;
    }
    double pitch,vel,duration,gate,block;
    if(argc!=7||number(argv[2],&pitch)||number(argv[3],&vel)||number(argv[4],&duration)||number(argv[5],&gate)||number(argv[6],&block)||duration<0.02||duration>30||gate<0||gate>duration||block<1||block>ECO_MAX_BLOCK||floor(block)!=block){
        fprintf(stderr,"usage: instrument OUTPUT_PREFIX PITCH VELOCITY DURATION GATE BLOCK\n");return 2;
    }
    uint32_t frames=(uint32_t)nearbyint(duration*ECO_SR);
    EcoState *s=malloc(sizeof(*s));if(!s)return 3;
    if(eco_init(s,pitch,vel)||eco_set_render(s,gate,frames)){free(s);return 2;}
    char path[4096];int len=snprintf(path,sizeof path,"%s.wav",argv[1]);
    if(len<0||(size_t)len>=sizeof path){free(s);return 2;}
    FILE *wav=fopen(path,"wb");
    len=snprintf(path,sizeof path,"%s.f64",argv[1]);
    FILE *raw=len<0||(size_t)len>=sizeof path?NULL:fopen(path,"wb");
    int bad=!wav||!raw;double buf[ECO_MAX_BLOCK];clock_t ticks=0;
    if(!bad)bad=header(wav,frames);
    for(uint32_t i=0;!bad&&i<frames;){
        size_t n=frames-i<(uint32_t)block?frames-i:(size_t)block;
        clock_t start=clock();bad=eco_process(s,buf,n)!=0;ticks+=clock()-start;
        if(!bad)bad=fwrite(buf,sizeof(double),n,raw)!=n;
        for(size_t k=0;k<n&&!bad;k++)bad=put16(wav,(unsigned)(int16_t)nearbyint(clip(buf[k],-1,1)*32767));
        i+=(uint32_t)n;
    }
    if(wav&&fclose(wav))bad=1;if(raw&&fclose(raw))bad=1;
    free(s);
    printf("{\"frames\":%u,\"process_cpu_seconds\":%.9g}\n",frames,(double)ticks/CLOCKS_PER_SEC);
    return bad?4:0;
}
#endif
