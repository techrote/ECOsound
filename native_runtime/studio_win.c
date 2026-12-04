/* Standalone Win32 / WinMM audition studio. No Python or remote DSP.
   Single UI/audio owner; device playback is experimental, not a hard-RT gate. */
#define UNICODE
#define _UNICODE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>
#include <mmsystem.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <math.h>
#include <wchar.h>
#include <string.h>
#include "runtime.h"

#define RATE 48000
#define BLOCK 256
#define BUFFERS 8
#define MAX_BANK 64
#define PATH_CAP 1024
#define RECORD_FRAMES (RATE*60)
#define ID_BANK 100
#define ID_VOICES 101
#define ID_GAIN 102
#define ID_PAN 103
#define ID_VELOCITY 104
#define ID_SUSTAIN 105
#define ID_PANIC 106
#define ID_RECORD 107
#define ID_EXPORT 108
#define KEY_X 22
#define KEY_Y 325
#define KEY_W 53
#define KEY_H 85
#define NOTE_KEYS 13

typedef struct {
    HMODULE dll;
    unsigned (*abi)(void),(*rate)(void);
    const char *(*genome)(void);
    size_t (*bytes)(void);
    ErRuntime *(*create)(unsigned,unsigned);
    void (*destroy)(ErRuntime *),(*reset)(ErRuntime *);
    unsigned (*active)(const ErRuntime *);
    int (*enqueue)(ErRuntime *,unsigned,unsigned,uint32_t,double,double);
    int (*process)(ErRuntime *,float *,size_t);
} API;
typedef struct {wchar_t dll[PATH_CAP],name[128],stem[128];} Entry;
static Entry bank[MAX_BANK];
static unsigned bank_count;
static wchar_t root[PATH_CAP];
static HWND window,combo,voices,gain_ctl,pan_ctl,vel_ctl,sustain_ctl,status_ctl,record_ctl;
static API api;
static ErRuntime *runtime;
static HWAVEOUT audio;
static HMIDIIN midi;
static WAVEHDR headers[BUFFERS];
static short pcm[BUFFERS][BLOCK*2];
static float signal[BLOCK*2];
static unsigned prepared;
static unsigned selected,voice_count=8;
static int keys[NOTE_KEYS],mouse_key=-1;
static const char keymap[]="AWSEDFTGYHUJK";
static const wchar_t *notes[]={L"C",L"C#",L"D",L"D#",L"E",L"F",L"F#",L"G",L"G#",L"A",L"A#",L"B",L"C"};
static short *recording;
static size_t recorded;
static unsigned redraw_counter;
static unsigned failures;
static double gain_value=.8,pan_value=0,velocity=.8;
static int sustain;
static const UINT timer_id=1;

static int joined(wchar_t *dest,size_t n,const wchar_t *a,const wchar_t *b){
    int z=swprintf(dest,n,L"%ls\\%ls",a,b);return z>0&&(size_t)z<n;
}
static void status(const wchar_t *message){if(status_ctl)SetWindowTextW(status_ctl,message);}
static void free_api(API *a){if(a->dll)FreeLibrary(a->dll);memset(a,0,sizeof(*a));}
static int load_api(const wchar_t *path,API *a,unsigned rate){
    memset(a,0,sizeof(*a));a->dll=LoadLibraryW(path);if(!a->dll)return 0;
    /* GetProcAddress returns a generic function pointer. Windows ABI supplies
       the typed entry point; memcpy avoids incompatible-function cast warnings. */
#define GET(field,name) do {FARPROC p=GetProcAddress(a->dll,name);if(!p)goto bad;memcpy(&a->field,&p,sizeof(a->field));}while(0)
    GET(abi,"er_abi");GET(rate,"er_rate");GET(genome,"er_genome");GET(bytes,"er_voice_bytes");
    GET(create,"er_create");GET(destroy,"er_destroy");GET(reset,"er_reset");
    GET(active,"er_active");GET(enqueue,"er_enqueue");GET(process,"er_process");
#undef GET
    if(a->abi()!=1||a->rate()!=rate)goto bad;
    return 1;
bad:free_api(a);return 0;
}
static unsigned scan(unsigned rate){
    wchar_t dir[PATH_CAP],pattern[PATH_CAP],part[32];
    swprintf(part,32,L"bank\\%u",rate);
    if(!joined(dir,PATH_CAP,root,part)||!joined(pattern,PATH_CAP,dir,L"*.dll"))return 0;
    WIN32_FIND_DATAW data;HANDLE h=FindFirstFileW(pattern,&data);if(h==INVALID_HANDLE_VALUE)return 0;
    unsigned n=0;
    do{
        if(data.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)continue;
        size_t len=wcslen(data.cFileName);
        if(len<5||len>=128||!joined(bank[n].dll,PATH_CAP,dir,data.cFileName))continue;
        wcsncpy(bank[n].stem,data.cFileName,len-4);bank[n].stem[len-4]=0;
        wcscpy(bank[n].name,bank[n].stem);
        wchar_t side[PATH_CAP];if(joined(side,PATH_CAP,dir,bank[n].stem)&&wcslen(side)+4<PATH_CAP){
            wcscat(side,L".txt");FILE *f=_wfopen(side,L"rb");
            if(f){char line[512];if(fgets(line,sizeof line,f)){
                line[strcspn(line,"\r\n")]=0;
                wchar_t name[128];
                if(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,line,-1,name,128)&&name[0])wcscpy(bank[n].name,name);
            }fclose(f);}
        }
        n++;
    }while(n<MAX_BANK&&FindNextFileW(h,&data));
    FindClose(h);return n;
}
static int self_test(unsigned expected){
    for(unsigned k=0;k<2;k++){
        unsigned rate=k?48000:44100,n=scan(rate);if(n!=expected)return 2;
        for(unsigned i=0;i<n;i++){
            API a;float out[BLOCK*2];
            if(!load_api(bank[i].dll,&a,rate))return 3;
            ErRuntime *r=a.create(4,350);if(!r){free_api(&a);return 4;}
            int bad=a.enqueue(r,0,ER_ON,1,220,.8)||a.enqueue(r,17,ER_ON,2,330,.7)||
                    a.process(r,out,BLOCK)||a.active(r)!=2;
            for(unsigned j=0;j<BLOCK*2;j++)if(!isfinite(out[j])||fabs(out[j])>1)bad=1;
            bad|=a.enqueue(r,0,ER_PANIC,0,0,0)||a.process(r,out,BLOCK)||a.active(r)!=0;
            for(unsigned j=0;j<BLOCK*2;j++)if(out[j]!=0)bad=1;
            a.destroy(r);free_api(&a);if(bad)return 5;
        }
    }return 0;
}
static void panic(void){
    memset(keys,0,sizeof keys);mouse_key=-1;sustain=0;
    if(sustain_ctl)SendMessageW(sustain_ctl,BM_SETCHECK,BST_UNCHECKED,0);
    if(runtime){api.reset(runtime);api.enqueue(runtime,0,ER_GAIN,0,0,gain_value);api.enqueue(runtime,0,ER_PAN,0,0,pan_value);}
    if(audio)waveOutReset(audio);
}
static void event(unsigned kind,uint32_t id,double pitch,double value){
    if(runtime&&api.enqueue(runtime,0,kind,id,pitch,value)){failures++;panic();status(L"Control queue overflow or invalid event; voices reset.");}
}
static double hz(unsigned note){return 440.0*pow(2.0,((double)note-69)/12);}
static void keyboard_note(unsigned key,int down){
    if(key>=NOTE_KEYS||keys[key]==down)return;
    keys[key]=down;
    event(down?ER_ON:ER_OFF,key+1,down?hz(60+key):0,down?velocity:0);
    RECT r={KEY_X,KEY_Y,KEY_X+KEY_W*NOTE_KEYS,KEY_Y+KEY_H};InvalidateRect(window,&r,FALSE);
}
static int select_bank(unsigned index,unsigned count){
    if(index>=bank_count)return 0;
    API next;if(!load_api(bank[index].dll,&next,RATE)){status(L"Could not load selected native instrument.");return 0;}
    ErRuntime *nr=next.create(count,350);
    if(!nr){free_api(&next);status(L"Voice memory allocation refused.");return 0;}
    if(runtime)api.destroy(runtime);
    free_api(&api);api=next;runtime=nr;selected=index;voice_count=count;
    panic();status(L"Native instrument loaded. Play the keys or connect MIDI.");
    return 1;
}
static void close_audio(void){
    if(audio){
        waveOutReset(audio);
        for(unsigned i=0;i<prepared;i++)waveOutUnprepareHeader(audio,&headers[i],sizeof(WAVEHDR));
        waveOutClose(audio);audio=NULL;prepared=0;
    }
}
static int open_audio(void){
    WAVEFORMATEX f={WAVE_FORMAT_PCM,2,RATE,RATE*4,4,16,0};
    if(waveOutOpen(&audio,WAVE_MAPPER,&f,0,0,CALLBACK_NULL)!=MMSYSERR_NOERROR){audio=NULL;return 0;}
    for(unsigned i=0;i<BUFFERS;i++){
        memset(&headers[i],0,sizeof(WAVEHDR));
        headers[i].lpData=(LPSTR)pcm[i];headers[i].dwBufferLength=sizeof pcm[i];
        if(waveOutPrepareHeader(audio,&headers[i],sizeof(WAVEHDR))!=MMSYSERR_NOERROR){close_audio();return 0;}
        prepared++;
    }return 1;
}
static void stop_record(void);
static void pump(void){
    if(!audio||!runtime)return;
    for(unsigned i=0;i<prepared;i++){
        if(headers[i].dwFlags&WHDR_INQUEUE)continue;
        if(api.process(runtime,signal,BLOCK)){
            memset(signal,0,sizeof signal);failures++;status(L"DSP fault: native voices reset.");
        }
        for(unsigned j=0;j<BLOCK*2;j++)pcm[i][j]=(short)lrint(fmax(-1,fmin(1,signal[j]))*32767);
        if(waveOutWrite(audio,&headers[i],sizeof(WAVEHDR))!=MMSYSERR_NOERROR){failures++;close_audio();status(L"Audio output failed; close and restart studio.");break;}
        if(recording){
            size_t n=RECORD_FRAMES-recorded;if(n>BLOCK)n=BLOCK;
            memcpy(recording+recorded*2,pcm[i],n*2*sizeof(short));recorded+=n;
            if(recorded==RECORD_FRAMES){stop_record();break;}
        }
    }
}
static void le16(FILE *f,unsigned x){fputc(x&255,f);fputc((x>>8)&255,f);}
static void le32(FILE *f,uint32_t x){le16(f,x&65535);le16(f,x>>16);}
static void stop_record(void){
    if(!recording)return;
    SYSTEMTIME now;GetLocalTime(&now);
    wchar_t name[96],path[PATH_CAP];
    swprintf(name,96,L"ECOsound-%04u%02u%02u-%02u%02u%02u.wav",now.wYear,now.wMonth,now.wDay,now.wHour,now.wMinute,now.wSecond);
    FILE *f=joined(path,PATH_CAP,root,name)?_wfopen(path,L"wb"):NULL;
    int ok=0;
    if(f){
        uint32_t bytes=(uint32_t)(recorded*4);
        fwrite("RIFF",1,4,f);le32(f,36+bytes);fwrite("WAVEfmt ",1,8,f);le32(f,16);
        le16(f,1);le16(f,2);le32(f,RATE);le32(f,RATE*4);le16(f,4);le16(f,16);
        fwrite("data",1,4,f);le32(f,bytes);
        size_t written=fwrite(recording,1,bytes,f);int error=fclose(f);ok=written==bytes&&!error;
    }
    free(recording);recording=NULL;recorded=0;
    SetWindowTextW(record_ctl,L"Record WAV (60s)");
    status(ok?L"Recording saved beside the studio executable.":L"Could not save recording.");
}
static void toggle_record(void){
    if(recording){stop_record();return;}
    if(!audio){status(L"No audio device is open.");return;}
    recording=malloc(RECORD_FRAMES*2*sizeof(short));recorded=0;
    if(recording){SetWindowTextW(record_ctl,L"Stop and save WAV");status(L"Recording native stereo output (maximum 60 seconds).");}
    else status(L"Recording buffer allocation failed.");
}
static HWND control(const wchar_t *klass,const wchar_t *name,DWORD style,int x,int y,int w,int h,int id){
    HWND c=CreateWindowW(klass,name,WS_CHILD|WS_VISIBLE|style,x,y,w,h,window,(HMENU)(INT_PTR)id,GetModuleHandleW(NULL),NULL);
    if(c)SendMessageW(c,WM_SETFONT,(WPARAM)GetStockObject(DEFAULT_GUI_FONT),TRUE);return c;
}
static HWND track(int id,int x,int y,int initial){
    HWND h=control(TRACKBAR_CLASSW,L"",TBS_HORZ|TBS_NOTICKS,x,y,220,27,id);
    SendMessageW(h,TBM_SETRANGE,TRUE,MAKELONG(0,100));SendMessageW(h,TBM_SETPOS,TRUE,initial);return h;
}
static void draw(HDC dc){
    RECT area={22,160,711,303};FillRect(dc,&area,(HBRUSH)(COLOR_WINDOW+1));
    FrameRect(dc,&area,(HBRUSH)GetStockObject(GRAY_BRUSH));
    SetBkMode(dc,TRANSPARENT);
    TextOutW(dc,30,166,L"Native stereo waveform / spectrum",32);
    HPEN p=CreatePen(PS_SOLID,1,RGB(32,98,139)),old=(HPEN)SelectObject(dc,p);
    for(unsigned i=0;i<BLOCK;i++){
        int x=30+(int)(i*440/(BLOCK-1)),y=233-(int)(signal[2*i]*62);
        if(!i)MoveToEx(dc,x,y,NULL);else LineTo(dc,x,y);
    }
    SelectObject(dc,old);DeleteObject(p);
    for(unsigned k=1;k<=16;k++){
        double re=0,im=0;
        for(unsigned j=0;j<BLOCK;j++){
            double theta=6.283185307179586*k*j/BLOCK;
            double v=(signal[j*2]+signal[j*2+1])*.5;
            re+=v*cos(theta);im+=v*sin(theta);
        }
        int h=(int)fmin(95,400*hypot(re,im)/BLOCK);
        RECT b={484+(int)k*13,286-h,493+(int)k*13,286};
        HBRUSH brush=CreateSolidBrush(RGB(65,126,156));FillRect(dc,&b,brush);DeleteObject(brush);
    }
    for(unsigned i=0;i<NOTE_KEYS;i++){
        RECT b={KEY_X+(int)i*KEY_W,KEY_Y,KEY_X+(int)(i+1)*KEY_W-2,KEY_Y+KEY_H};
        HBRUSH brush=CreateSolidBrush(keys[i]?RGB(111,178,221):(wcslen(notes[i])==2?RGB(198,205,215):RGB(245,247,250)));
        FillRect(dc,&b,brush);DeleteObject(brush);FrameRect(dc,&b,(HBRUSH)GetStockObject(GRAY_BRUSH));
        wchar_t label[32];swprintf(label,32,L"%ls / %lc",notes[i],(wint_t)keymap[i]);
        DrawTextW(dc,label,-1,&b,DT_CENTER|DT_VCENTER|DT_SINGLELINE);
    }
    if(runtime){
        wchar_t s[256];swprintf(s,256,L"Native state: %llu B/voice  |  Active: %u/%u  |  Faults: %u  |  48 kHz",
            (unsigned long long)api.bytes(),api.active(runtime),voice_count,failures);
        TextOutW(dc,22,420,s,(int)wcslen(s));
    }
}
static const unsigned polyphony[]={1,4,8,16,32};
static LRESULT CALLBACK proc(HWND h,UINT msg,WPARAM w,LPARAM l){
    switch(msg){
    case WM_CREATE:
        window=h;
        control(L"STATIC",L"ECOsound | Native evolved instrument studio",0,22,12,660,24,0);
        combo=control(L"COMBOBOX",L"",CBS_DROPDOWNLIST|WS_VSCROLL,22,39,340,260,ID_BANK);
        voices=control(L"COMBOBOX",L"",CBS_DROPDOWNLIST,380,39,112,200,ID_VOICES);
        control(L"STATIC",L"Master gain",0,22,75,105,20,0);gain_ctl=track(ID_GAIN,130,72,80);
        control(L"STATIC",L"Stereo pan",0,22,108,105,20,0);pan_ctl=track(ID_PAN,130,105,50);
        control(L"STATIC",L"Velocity",0,380,75,80,20,0);vel_ctl=track(ID_VELOCITY,465,72,80);
        sustain_ctl=control(L"BUTTON",L"Sustain",BS_AUTOCHECKBOX,380,109,100,25,ID_SUSTAIN);
        control(L"BUTTON",L"Panic",BS_PUSHBUTTON,485,109,92,25,ID_PANIC);
        control(L"BUTTON",L"Export folder",BS_PUSHBUTTON,585,109,122,25,ID_EXPORT);
        record_ctl=control(L"BUTTON",L"Record WAV (60s)",BS_PUSHBUTTON,500,39,207,27,ID_RECORD);
        status_ctl=control(L"STATIC",L"Starting...",0,22,451,690,40,0);
        for(unsigned i=0;i<bank_count;i++)SendMessageW(combo,CB_ADDSTRING,0,(LPARAM)bank[i].name);
        for(unsigned i=0;i<5;i++){wchar_t s[24];swprintf(s,24,L"%u voices",polyphony[i]);SendMessageW(voices,CB_ADDSTRING,0,(LPARAM)s);}
        SendMessageW(combo,CB_SETCURSEL,0,0);SendMessageW(voices,CB_SETCURSEL,2,0);
        if(!select_bank(0,8))return -1;
        if(!open_audio())status(L"Native instruments loaded; no compatible 48 kHz audio device.");
        if(midiInGetNumDevs()&&midiInOpen(&midi,0,(DWORD_PTR)h,0,CALLBACK_WINDOW)==MMSYSERR_NOERROR){
            if(midiInStart(midi)!=MMSYSERR_NOERROR){midiInClose(midi);midi=NULL;}
        }else midi=NULL;
        SetTimer(h,timer_id,10,NULL);return 0;
    case WM_TIMER:
        if(w==timer_id){pump();if(++redraw_counter%3==0){RECT r={20,155,715,444};InvalidateRect(h,&r,FALSE);}}return 0;
    case WM_COMMAND:{
        int id=LOWORD(w),code=HIWORD(w);
        if(id==ID_BANK&&code==CBN_SELCHANGE){
            LRESULT i=SendMessageW(combo,CB_GETCURSEL,0,0);
            if(i>=0&&!select_bank((unsigned)i,voice_count))SendMessageW(combo,CB_SETCURSEL,selected,0);
        }else if(id==ID_VOICES&&code==CBN_SELCHANGE){
            LRESULT i=SendMessageW(voices,CB_GETCURSEL,0,0);
            if(i>=0&&i<5&&!select_bank(selected,polyphony[i]))
                for(unsigned j=0;j<5;j++)if(polyphony[j]==voice_count)SendMessageW(voices,CB_SETCURSEL,j,0);
        }else if(id==ID_SUSTAIN){sustain=SendMessageW(sustain_ctl,BM_GETCHECK,0,0)==BST_CHECKED;event(ER_SUSTAIN,0,0,sustain);}
        else if(id==ID_PANIC)panic();
        else if(id==ID_RECORD)toggle_record();
        else if(id==ID_EXPORT){
            wchar_t part[160],path[PATH_CAP];swprintf(part,160,L"exports\\48000\\%ls",bank[selected].stem);
            if(joined(path,PATH_CAP,root,part))ShellExecuteW(h,L"open",path,NULL,NULL,SW_SHOWNORMAL);
        }
        return 0;}
    case WM_HSCROLL:{
        HWND c=(HWND)l;double p=SendMessageW(c,TBM_GETPOS,0,0)/100.;
        if(c==gain_ctl){gain_value=p;event(ER_GAIN,0,0,p);}
        else if(c==pan_ctl){pan_value=p*2-1;event(ER_PAN,0,0,pan_value);}
        else if(c==vel_ctl)velocity=fmax(.01,p);
        return 0;}
    case MM_MIM_DATA:{
        unsigned data=(unsigned)l,op=data&0xf0,channel=data&15,n=(data>>8)&127,v=(data>>16)&127;
        uint32_t id=4096+channel*128+n;double pitch=hz(n);
        if(op==0x90&&v&&pitch>=16&&pitch<=8000)event(ER_ON,id,pitch,v/127.);
        else if(op==0x80||(op==0x90&&!v))event(ER_OFF,id,0,0);
        else if(op==0xb0&&n==64){sustain=v>=64;SendMessageW(sustain_ctl,BM_SETCHECK,sustain?BST_CHECKED:BST_UNCHECKED,0);event(ER_SUSTAIN,0,0,sustain);}
        else if(op==0xb0&&(n==120||n==123))panic();
        return 0;}
    case WM_LBUTTONDOWN:{
        int x=(short)LOWORD(l),y=(short)HIWORD(l);
        if(x>=KEY_X&&x<KEY_X+KEY_W*NOTE_KEYS&&y>=KEY_Y&&y<KEY_Y+KEY_H){
            mouse_key=(x-KEY_X)/KEY_W;SetCapture(h);keyboard_note((unsigned)mouse_key,1);
        }return 0;}
    case WM_LBUTTONUP:if(mouse_key>=0){keyboard_note((unsigned)mouse_key,0);mouse_key=-1;ReleaseCapture();}return 0;
    case WM_CAPTURECHANGED:if(mouse_key>=0){keyboard_note((unsigned)mouse_key,0);mouse_key=-1;}return 0;
    case WM_ACTIVATEAPP:if(!w)panic();return 0;
    case WM_PAINT:{PAINTSTRUCT ps;HDC dc=BeginPaint(h,&ps);draw(dc);EndPaint(h,&ps);return 0;}
    case WM_DESTROY:
        KillTimer(h,timer_id);close_audio();
        if(midi){midiInStop(midi);midiInReset(midi);midiInClose(midi);midi=NULL;}
        if(recording)stop_record();
        if(runtime){api.destroy(runtime);runtime=NULL;}free_api(&api);PostQuitMessage(0);return 0;
    }
    return DefWindowProcW(h,msg,w,l);
}
int WINAPI WinMain(HINSTANCE inst,HINSTANCE prev,LPSTR cmd,int show){
    (void)prev;(void)cmd;
    DWORD n=GetModuleFileNameW(NULL,root,PATH_CAP);if(!n||n>=PATH_CAP)return 1;
    wchar_t *slash=wcsrchr(root,L'\\');if(!slash)return 1;*slash=0;
    if(wcsstr(GetCommandLineW(),L"--self-test-expanded"))return self_test(32);
    if(wcsstr(GetCommandLineW(),L"--self-test"))return self_test(8);
    bank_count=scan(RATE);if(!bank_count){MessageBoxW(NULL,L"Extract the complete native runtime ZIP.",L"ECOsound",MB_ICONERROR);return 1;}
    INITCOMMONCONTROLSEX ic={sizeof ic,ICC_BAR_CLASSES};InitCommonControlsEx(&ic);
    WNDCLASSW c={0};c.lpfnWndProc=proc;c.hInstance=inst;c.lpszClassName=L"ECOsoundStudioV1";
    c.hCursor=LoadCursor(NULL,IDC_ARROW);c.hbrBackground=(HBRUSH)(COLOR_BTNFACE+1);
    if(!RegisterClassW(&c))return 1;
    HWND h=CreateWindowW(c.lpszClassName,L"ECOsound — Evolved Instrument Runtime",WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX,
        CW_USEDEFAULT,CW_USEDEFAULT,755,550,NULL,NULL,inst,NULL);
    if(!h)return 1;ShowWindow(h,show);UpdateWindow(h);
    MSG m;int result;
    while((result=GetMessageW(&m,NULL,0,0))>0){
        if((m.message==WM_KEYDOWN||m.message==WM_KEYUP)&&!SendMessageW(combo,CB_GETDROPPEDSTATE,0,0)){
            const char *k=m.wParam<128?strchr(keymap,(int)m.wParam):NULL;
            if(k&&*k){keyboard_note((unsigned)(k-keymap),m.message==WM_KEYDOWN);continue;}
        }
        TranslateMessage(&m);DispatchMessageW(&m);
    }return result<0?1:(int)m.wParam;
}
