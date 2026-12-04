/* Independent executable: emit causal stream and verify arbitrary partitioning. */
#include "instrument.c"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do{if(!(x)){fprintf(stderr,"oversampling contract failed at %d: %s\n",__LINE__,#x);return 1;}}while(0)
static int run(EcoState*s,double *out,unsigned n,unsigned gate,int alternate){
    unsigned sizes[]={1,17,31,127,509,1024};unsigned part=0;
    for(unsigned i=0;i<n;){
        if(i==gate&&eco_note_off(s))return 1;
        unsigned k=alternate?sizes[part++%6]:256;
        if(k>n-i)k=n-i;
        if(i<gate&&k>gate-i)k=gate-i;
        if(eco_process(s,out+i,k))return 1;i+=k;
    }return 0;
}
int main(int argc,char**argv){
    CHECK(argc==2);unsigned n=eco_sample_rate()/2,gate=eco_sample_rate()/4;
    EcoState*a=malloc(eco_state_size()),*b=malloc(eco_state_size());double*x=malloc(n*sizeof(double)),*y=malloc(n*sizeof(double));CHECK(a&&b&&x&&y);
    CHECK(eco_oversample_factor()==2||eco_oversample_factor()==4);CHECK(eco_stream_latency_frames()==10);
    CHECK(!eco_init(a,220,.8)&&!eco_init(b,220,.8));CHECK(!run(a,x,n,gate,0)&&!run(b,y,n,gate,1));CHECK(!memcmp(x,y,n*sizeof(double)));
    FILE*f=fopen(argv[1],"wb");CHECK(f);CHECK(fwrite(x,sizeof(double),n,f)==n);CHECK(!fclose(f));eco_panic(a);CHECK(!eco_process(a,x,1024));for(unsigned i=0;i<1024;i++)CHECK(x[i]==0);
    free(a);free(b);free(x);free(y);return 0;
}
