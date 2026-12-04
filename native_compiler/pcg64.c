/* Portable PCG64 XSL RR 128/64 recurrence. Included in generated source only
   for the explicit stochastic compile profile. SeedSequence is evaluated by
   NumPy at compile time; state and increment are retained in the IR. */
static uint64_t mulhi64(uint64_t a,uint64_t b){
    uint64_t a0=(uint32_t)a,a1=a>>32,b0=(uint32_t)b,b1=b>>32;
    uint64_t w0=a0*b0,t=a1*b0+(w0>>32),w1=(uint32_t)t,w2=t>>32;
    w1+=a0*b1;
    return a1*b1+w2+(w1>>32);
}
static uint64_t pcg_word(EcoNode *n){
    const uint64_t ml=UINT64_C(0x4385df649fccf645),mh=UINT64_C(0x2360ed051fc65da4);
    uint64_t a=n->rng_lo,b=n->rng_hi,lo=a*ml;
    uint64_t hi=mulhi64(a,ml)+a*mh+b*ml;
    n->rng_lo=lo+n->rng_inc_lo;
    n->rng_hi=hi+n->rng_inc_hi+(n->rng_lo<lo);
    uint64_t x=n->rng_lo^n->rng_hi;unsigned r=(unsigned)(n->rng_hi>>58);
    return (x>>r)|(x<<((0u-r)&63u));
}
static double pcg_uniform(EcoNode *n){return -1.0+2.0*(double)(pcg_word(n)>>11)*0x1.0p-53;}
static double pcg_noise(EcoNode *n,double color){
    double x=pcg_uniform(n);
    if(color<0){double y=.12*x+n->z1;n->z1=.88*y;return (1+color)*x-color*(3*y);}
    double y=.5*x+n->z1;n->z1=-.5*x;return (1-color)*x+color*y;
}
static double pcg_hold(EcoNode *n,double t,double rate,int smooth){
    uint64_t bucket=(uint64_t)floor(t*rate);
    if(bucket!=n->last){n->hold=pcg_uniform(n);n->last=bucket;}
    if(!smooth)return n->hold;
    double y=n->c0*n->hold+n->z1;n->z1=n->a1*y;return y;
}
