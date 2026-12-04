/* Detached adversarial ABI witness; uses controlled instrument.c only. */
#include "runtime.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do {if(!(x)){fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);exit(1);}}while(0)
static void ev(ErRuntime*r,unsigned delay,unsigned kind,uint32_t id,double pitch,double value){CHECK(er_enqueue(r,delay,kind,id,pitch,value)==ER_OK);}
static void run(ErRuntime*r,float *out,size_t n){CHECK(er_process(r,out,n)==ER_OK);for(size_t i=0;i<n*2;i++)CHECK(isfinite(out[i])&&fabsf(out[i])<=1);}
static void advance(ErRuntime*r,size_t n){float out[2048];while(n){size_t k=n>1024?1024:n;run(r,out,k);n-=k;}}
static void silent(float *out,size_t n){for(size_t i=0;i<n*2;i++)CHECK(out[i]==0);}
static void queue_wrap(void){
    ErRuntime *a=er_create(1,20),*b=er_create(1,20);CHECK(a&&b);
    float x[768],y[768],z[2]={7,7};
    ev(a,0,ER_ON,1,220,.8);ev(b,0,ER_ON,1,220,.8);
    /* Leave half of the queue pending while refilling across its ring boundary. */
    for(unsigned i=1;i<256;i++)ev(a,i,ER_GAIN,0,0,(i%17)/16.0);
    CHECK(er_enqueue(a,256,ER_GAIN,0,0,.5)==ER_FULL);
    CHECK(er_process(a,z,0)==ER_OK&&er_frame(a)==0&&z[0]==7&&z[1]==7);
    run(a,x,128);
    CHECK(er_enqueue(a,0,ER_GAIN,0,0,.5)==ER_ORDER);
    for(unsigned i=256;i<384;i++)ev(a,i-128,ER_GAIN,0,0,(i%17)/16.0);
    CHECK(er_enqueue(a,256,ER_GAIN,0,0,.5)==ER_FULL);
    run(a,x+256,256);
    for(unsigned i=0;i<384;i++){
        if(i)ev(b,0,ER_GAIN,0,0,(i%17)/16.0);
        run(b,y+2*i,1);
    }
    CHECK(!memcmp(x,y,sizeof x));CHECK(er_frame(a)==384&&er_frame(b)==384);
    er_destroy(a);er_destroy(b);puts("PASS queue wrap, full/order rejection, zero-block no-op, samplewise oracle");
}
static void capacity(void){
    CHECK(!er_create(0,20)&&!er_create(33,20)&&!er_create(1,0)&&!er_create(1,10001));
    ErRuntime*r=er_create(32,20);CHECK(r);float x[2048];
    for(unsigned i=0;i<32;i++)ev(r,0,ER_ON,i,180+i*3,.8);
    run(r,x,1024);CHECK(er_active(r)==32&&er_steals(r)==0);
    ev(r,0,ER_ON,1,240,.5);run(r,x,1);CHECK(er_active(r)==32&&er_steals(r)==0);
    ev(r,0,ER_ON,99,320,.8);run(r,x,1);CHECK(er_active(r)==32&&er_steals(r)==1);
    ev(r,0,ER_SUSTAIN,0,0,1);
    for(unsigned i=0;i<32;i++)ev(r,0,ER_OFF,i,0,0);
    ev(r,0,ER_OFF,99,0,0);advance(r,er_rate()/10);CHECK(er_active(r)==32);
    ev(r,0,ER_SUSTAIN,0,0,0);advance(r,er_rate()*20/1000);CHECK(er_active(r)==0);
    run(r,x,1024);silent(x,1024);
    er_destroy(r);puts("PASS 32 voices, retrigger identity, stealing, sustain, bounded release");
}
static void panic_and_fault(void){
    ErRuntime*r=er_create(4,20);CHECK(r);float x[2048];
    ev(r,0,ER_ON,1,220,.8);ev(r,100,ER_PANIC,0,0,0);ev(r,200,ER_ON,2,330,.8);
    run(r,x,100);CHECK(er_active(r)==1);
    run(r,x,100);silent(x,100);CHECK(er_active(r)==0);
    run(r,x,100);CHECK(er_active(r)==1); /* scheduled panic retains later events */
    ev(r,100,ER_ON,3,440,.8);er_reset(r);run(r,x,256);silent(x,256);CHECK(er_frame(r)==256&&er_active(r)==0);
    er_reset(r);ev(r,0,ER_ON,1,220,.8);ev(r,17,ER_ON,2,777,.8);ev(r,50,ER_ON,3,440,.8);
    CHECK(er_process(r,x,128)==ER_DSP);silent(x,128);CHECK(er_frame(r)==128&&er_active(r)==0);
    run(r,x,128);silent(x,128);CHECK(er_frame(r)==256);
    ev(r,0,ER_ON,4,330,.8);run(r,x,128);CHECK(er_active(r)==1);
    er_destroy(r);puts("PASS scheduled panic, emergency reset, mid-block DSP fault containment and recovery");
}
int main(void){printf("fixture rate %u Hz; ABI %u\n",er_rate(),er_abi());CHECK(er_abi()==1);queue_wrap();capacity();panic_and_fault();return 0;}
