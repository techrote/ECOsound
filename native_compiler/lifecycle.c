/* Compile this harness against each independently generated C instrument. */
#include "instrument.c"
#include <stdio.h>
#include <stdlib.h>
#define CHECK(x) do { if(!(x)){fprintf(stderr,"lifecycle line %d\n",__LINE__);return 1;} } while(0)
int main(void){
    EcoState *a=malloc(eco_state_size()),*b=malloc(eco_state_size());
    double x[4096],y[4096],z[64];
    CHECK(a&&b);
    CHECK(eco_init(a,15,1)==-1);
    CHECK(eco_init(a,220,0.8)==0&&eco_init(b,220,0.8)==0);
    CHECK(eco_process(a,x,1025)==-1);
    CHECK(eco_process(a,x,1024)==0);
    CHECK(eco_note_off(a)==0);
    CHECK(eco_process(a,x+1024,1024)==0);
    CHECK(eco_process(a,x+2048,1024)==0);
    CHECK(eco_process(a,x+3072,1024)==0);
    const size_t partitions[]={1,16,32,64,128,256,512,3,17,1000};
    size_t i=0,k=0;
    while(i<4096){
        if(i==1024)CHECK(eco_note_off(b)==0);
        size_t next=i<1024?1024:4096,n=partitions[k++%10];
        if(n>next-i)n=next-i;
        CHECK(eco_process(b,y+i,n)==0);
        i+=n;
    }
    CHECK(memcmp(x,y,sizeof x)==0);
    CHECK(eco_note_off(b)==0);
    eco_panic(b);
    CHECK(eco_process(b,z,64)==0);
    for(i=0;i<64;i++)CHECK(z[i]==0);
    CHECK(eco_init(b,220,0.8)==0);
    CHECK(eco_process(b,y,1024)==0&&memcmp(x,y,1024*sizeof(double))==0);
    CHECK(eco_init(b,220,0.0)==0);
    CHECK(eco_process(b,z,64)==0);
    for(i=0;i<64;i++)CHECK(z[i]==0);
    free(a);free(b);
    puts("lifecycle PASS: note-off, irregular partitions, reset, panic, bounds, silent velocity");
    return 0;
}
