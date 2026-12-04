/* Independent direct-mono witness and runtime lifecycle. */
#include "runtime.c"
#include <stdio.h>
#define REQUIRE(x) do {if(!(x)){fprintf(stderr,"contract failure at %d: %s\n",__LINE__,#x);return 1;}}while(0)
static int schedule(ErRuntime *r){
    return er_enqueue(r,0,ER_ON,1,220,.7)||
           er_enqueue(r,13,ER_ON,2,330,.65)||
           er_enqueue(r,83,ER_VOICE_PAN,2,0,.75)||
           er_enqueue(r,121,ER_GAIN,0,0,.4)||
           er_enqueue(r,127,ER_SUSTAIN,0,0,1)||
           er_enqueue(r,257,ER_OFF,1,0,0)||
           er_enqueue(r,511,ER_ON,3,440,.6)||
           er_enqueue(r,700,ER_SUSTAIN,0,0,0)||
           er_enqueue(r,1001,ER_OFF,3,0,0)||
           er_enqueue(r,1200,ER_OFF,2,0,0)||
           er_enqueue(r,1401,ER_PAN,0,0,-.5)||
           er_enqueue(r,2048,ER_PANIC,0,0,0)||
           er_enqueue(r,2300,ER_ON,4,196,.7);
}
int main(void){
    ErRuntime *m=er_create(1,20),*a=er_create(2,20),*b=er_create(2,20);
    EcoState *direct=malloc(eco_state_size());
    double mono[1024];float x[8192],y[8192];
    REQUIRE(m&&a&&b&&direct);
    REQUIRE(!er_create(0,10)&&!er_create(33,10)&&!er_create(1,0));
    REQUIRE(!eco_init(direct,220,.7)&&!eco_process(direct,mono,1024));
    REQUIRE(!er_enqueue(m,0,ER_ON,9,220,.7)&&!er_process(m,x,1024));
    for(unsigned i=0;i<1024;i++)REQUIRE(x[2*i]==(float)(mono[i]*.5)&&x[2*i+1]==x[2*i]);
    REQUIRE(!schedule(a)&&!schedule(b));
    for(unsigned i=0;i<4096;i+=1024)REQUIRE(!er_process(a,x+2*i,1024));
    const unsigned parts[]={1,17,32,128,3,511,1024,15,255};
    for(unsigned i=0,j=0;i<4096;j++){
        unsigned n=parts[j%9];if(n>4096-i)n=4096-i;
        REQUIRE(!er_process(b,y+2*i,n));i+=n;
    }
    REQUIRE(!memcmp(x,y,sizeof x)&&er_frame(a)==4096&&er_frame(b)==4096);
    REQUIRE(er_steals(a)==1&&er_steals(b)==1);
    for(unsigned i=2048*2;i<2300*2;i++)REQUIRE(x[i]==0);
    for(unsigned i=0;i<8192;i++)REQUIRE(isfinite(x[i])&&fabs(x[i])<=1);
    er_reset(a);
    REQUIRE(er_frame(a)==0&&er_active(a)==0&&er_steals(a)==0);
    REQUIRE(!er_enqueue(a,0,ER_ON,1,220,.7)&&!er_enqueue(a,0,ER_SUSTAIN,0,0,1));
    REQUIRE(!er_enqueue(a,0,ER_OFF,1,0,0)&&!er_process(a,x,1024)&&er_active(a)==1);
    REQUIRE(!er_enqueue(a,0,ER_SUSTAIN,0,0,0)&&!er_process(a,x,1024)&&er_active(a)==0);
    REQUIRE(er_enqueue(a,0,ER_ON,1,15,.5)==ER_INVALID);
    REQUIRE(er_enqueue(a,0,ER_ON,1,220,NAN)==ER_INVALID);
    REQUIRE(er_enqueue(a,0,ER_PAN,1,0,2)==ER_INVALID);
    REQUIRE(er_process(a,x,1025)==ER_INVALID);
    REQUIRE(!er_enqueue(a,10,ER_GAIN,0,0,.5));
    REQUIRE(er_enqueue(a,9,ER_GAIN,0,0,.5)==ER_ORDER);
    for(unsigned i=1;i<ER_MAX_EVENTS;i++)REQUIRE(!er_enqueue(a,10,ER_GAIN,0,0,.5));
    REQUIRE(er_enqueue(a,10,ER_GAIN,0,0,.5)==ER_FULL);
    REQUIRE(!er_process(a,x,11)&&!er_enqueue(a,0,ER_PANIC,0,0,0));
    REQUIRE(!er_process(a,x,32));
    for(unsigned i=0;i<64;i++)REQUIRE(x[i]==0);
    free(direct);er_destroy(m);er_destroy(a);er_destroy(b);
    puts("PASS direct native mono, partition identity, stealing, sustain, panic, bounds");
    return 0;
}
