typedef unsigned long size_t;
extern void* hp_init(unsigned int, int) __asm__("_Z19vafx_hp_effect_initji");
extern void hp_deinit(void*) __asm__("_Z21vafx_hp_effect_deinitPv");
extern void hp_process(void*,void*,size_t) __asm__("_Z22vafx_hp_effect_processPvS_m");
extern void hp_get(void*,void*) __asm__("_Z29vafx_hp_effect_get_parametersPvS_");
extern void hp_set(void*,void*) __asm__("_Z29vafx_hp_effect_set_parametersPvS_");
static long io(long op,long fd,void* p,long n){register long x0 asm("x0")=fd;register void*x1 asm("x1")=p;register long x2 asm("x2")=n;register long x8 asm("x8")=op;asm volatile("svc 0":"+r"(x0):"r"(x1),"r"(x2),"r"(x8):"memory");return x0;}
static void quit(int c){register long x0 asm("x0")=c;register long x8 asm("x8")=93;asm volatile("svc 0"::"r"(x0),"r"(x8):"memory");__builtin_unreachable();}
static short buf[512];static int p[31];
void _start(void){
 void* ctx=hp_init(48000,1);
 if(!ctx)quit(1);
 if (io(63,0,p,sizeof p)!=sizeof p)quit(5); hp_set(ctx,p);
 for(;;){long n=0;while(n<sizeof buf){long r=io(63,0,(char*)buf+n,sizeof buf-n);if(r<0)quit(2);if(r==0)break;n+=r;}if(!n)break;if(n%4)quit(3);hp_process(ctx,buf,n);if(io(64,1,buf,n)!=n)quit(4);}
 hp_deinit(ctx);quit(0);
}
