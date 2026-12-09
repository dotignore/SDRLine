#include <libbladeRF.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#include <stdlib.h>
#include <inttypes.h>
#include <stdarg.h>
#include <math.h>
#include <time.h>
#include <windows.h>
#include <direct.h>
#include <io.h>
#include <errno.h>
#include <signal.h>
#include <cJSON.h>

/* Ctrl+C sets this; the repeat loop finishes the current step and exits. */
static volatile sig_atomic_t stop_requested=0;
static BOOL WINAPI console_ctrl_handler(DWORD type){
    if(type==CTRL_C_EVENT||type==CTRL_BREAK_EVENT||type==CTRL_CLOSE_EVENT){stop_requested=1;return TRUE;}
    return FALSE;
}

/* Settings are loaded from capture_iq.json before any hardware access.
 * Frequencies: Hz; time: ms; gain: dB. IQ stays at the full sample rate. */
static const char *device_identifier;
static unsigned int rx_channel_index;
static uint64_t start_frequency_hz;
static uint64_t stop_frequency_hz;
static uint64_t first_segment_width_hz;
static uint64_t segment_width_hz;
static uint64_t segment_step_hz;   /* шаг старта сегмента; 0 => = segment_width_hz (стык-в-стык, без перекрытия) */
static unsigned int sample_rate_hz;
static unsigned int analog_bandwidth_hz;
static int rx_gain_db;
static bool clamp_gain_to_device_max;
static unsigned int capture_duration_ms;
static unsigned int warmup_duration_ms;
static unsigned int capture_max_attempts;
static unsigned int reopen_after_failed_attempts;
static bool high_process_priority;
static bool enable_usb_raw_io;
static bladerf_gain_mode gain_mode;
static bladerf_format sample_format;
static bool sample_is_8bit;  /* true для SC8_Q7_META: по USB 8 бит, внутри расширяем до Q11 */
static unsigned int stream_num_buffers;
static unsigned int stream_buffer_samples;
static unsigned int stream_num_transfers;
static unsigned int read_chunk_samples;
static unsigned int timeout_ms;
static unsigned int fft_size;
static unsigned int fft_hop_samples;
static unsigned int spectrum_grid_hz;
static bool save_raw_iq;
static bool correct_iq;   /* убрать DC и рассогласование I/Q (центр чанка + зеркала), как Airspy HF+ */
static const char *output_root_directory;
static const char *output_directory_prefix;

static FILE *log_file;
static LARGE_INTEGER timer_frequency, timer_start;
static double seconds_now(void) {
    LARGE_INTEGER now; QueryPerformanceCounter(&now);
    return (double)(now.QuadPart-timer_start.QuadPart)/(double)timer_frequency.QuadPart;
}
static void log_message(const char *fmt, ...) {
    va_list args; char text[2048];
    va_start(args,fmt); vsnprintf(text,sizeof(text),fmt,args); va_end(args);
    fprintf(stderr,"[+%9.3f s] %s\n",seconds_now(),text); fflush(stderr);
    if(log_file){fprintf(log_file,"[+%9.3f s] %s\n",seconds_now(),text);fflush(log_file);}
}
static int check(int status,const char *operation) {
    if(status<0)log_message("ERROR %s: %s (%d)",operation,bladerf_strerror(status),status);
    return status;
}
/* Flat JSON settings: require all keys, reject unknown/duplicate keys and
 * incorrect types. cJSON owns strings for the lifetime of this process. */
typedef enum {CFG_U32,CFG_U64,CFG_INT,CFG_BOOL,CFG_TEXT,CFG_TEXT_NULL,CFG_GAIN_MODE,CFG_FORMAT} config_kind;
typedef struct {const char *name;config_kind kind;void *target;} config_setting;
static const config_setting config_settings[]={
    {"device_identifier", CFG_TEXT_NULL, &device_identifier},
    {"rx_channel_index", CFG_U32, &rx_channel_index},
    {"start_frequency_hz", CFG_U64, &start_frequency_hz},
    {"stop_frequency_hz", CFG_U64, &stop_frequency_hz},
    {"first_segment_width_hz", CFG_U64, &first_segment_width_hz},
    {"segment_width_hz", CFG_U64, &segment_width_hz},
    {"segment_step_hz", CFG_U64, &segment_step_hz},
    {"sample_rate_hz", CFG_U32, &sample_rate_hz},
    {"analog_bandwidth_hz", CFG_U32, &analog_bandwidth_hz},
    {"rx_gain_db", CFG_INT, &rx_gain_db},
    {"clamp_gain_to_device_max", CFG_BOOL, &clamp_gain_to_device_max},
    {"capture_duration_ms", CFG_U32, &capture_duration_ms},
    {"warmup_duration_ms", CFG_U32, &warmup_duration_ms},
    {"capture_max_attempts", CFG_U32, &capture_max_attempts},
    {"reopen_after_failed_attempts", CFG_U32, &reopen_after_failed_attempts},
    {"high_process_priority", CFG_BOOL, &high_process_priority},
    {"enable_usb_raw_io", CFG_BOOL, &enable_usb_raw_io},
    {"gain_mode", CFG_GAIN_MODE, &gain_mode},
    {"sample_format", CFG_FORMAT, &sample_format},
    {"stream_num_buffers", CFG_U32, &stream_num_buffers},
    {"stream_buffer_samples", CFG_U32, &stream_buffer_samples},
    {"stream_num_transfers", CFG_U32, &stream_num_transfers},
    {"read_chunk_samples", CFG_U32, &read_chunk_samples},
    {"timeout_ms", CFG_U32, &timeout_ms},
    {"fft_size", CFG_U32, &fft_size},
    {"fft_hop_samples", CFG_U32, &fft_hop_samples},
    {"spectrum_grid_hz", CFG_U32, &spectrum_grid_hz},
    {"save_raw_iq", CFG_BOOL, &save_raw_iq},
    {"correct_iq", CFG_BOOL, &correct_iq},
    {"output_root_directory", CFG_TEXT, &output_root_directory},
    {"output_directory_prefix", CFG_TEXT, &output_directory_prefix},

};
static cJSON *config_document;
static char *config_json;
static size_t config_json_size;
static char config_path[MAX_PATH],resolved_output_root[MAX_PATH];
static void free_config(void){cJSON_Delete(config_document);free(config_json);}
static int config_error(const char *key,const char *reason){
    log_message("ERROR config '%s': %s",key,reason);return -1;
}
static bool is_file(const char *path){DWORD attr=GetFileAttributesA(path);return attr!=INVALID_FILE_ATTRIBUTES&&!(attr&FILE_ATTRIBUTE_DIRECTORY);}
static int find_config(const char *requested){
    char exe[MAX_PATH],folder[MAX_PATH],candidate[MAX_PATH];
    if(requested){
        DWORD n=GetFullPathNameA(requested,MAX_PATH,config_path,NULL);
        if(!n||n>=MAX_PATH)return config_error("--config","path is too long or invalid");
        return 0;
    }
    DWORD n=GetModuleFileNameA(NULL,exe,MAX_PATH);
    if(n&&n<MAX_PATH){
        char *slash=strrchr(exe,'\\');if(slash){
            *slash=0;strcpy(folder,exe);
            slash=strrchr(folder,'\\');
            if(slash){
                *slash=0;
                if(snprintf(candidate,sizeof(candidate),"%s/capture_iq.json",folder)<(int)sizeof(candidate)&&is_file(candidate)){
                    GetFullPathNameA(candidate,MAX_PATH,config_path,NULL);return 0;
                }
            }
            if(snprintf(candidate,sizeof(candidate),"%s/capture_iq.json",exe)<(int)sizeof(candidate)&&is_file(candidate)){
                GetFullPathNameA(candidate,MAX_PATH,config_path,NULL);return 0;
            }
        }
    }
    if(is_file("capture_iq.json")){GetFullPathNameA("capture_iq.json",MAX_PATH,config_path,NULL);return 0;}
    return config_error("capture_iq.json","not found beside project/build executable or in working directory; use --config PATH");
}
static int load_config(const char *requested){
    if(find_config(requested)<0)return -1;
    FILE *file=fopen(config_path,"rb");
    if(!file){log_message("ERROR cannot open config %s: %s",config_path,strerror(errno));return -1;}
    if(fseek(file,0,SEEK_END)){fclose(file);return config_error("file","cannot read file size");}
    long size=ftell(file);
    if(size<=0||size>65536){fclose(file);return config_error("file","must contain 1..65536 bytes");}
    rewind(file);config_json=malloc((size_t)size+1);
    if(!config_json){fclose(file);return config_error("file","out of memory");}
    atexit(free_config);
    size_t read=fread(config_json,1,(size_t)size,file);int rc=fclose(file);
    if(read!=(size_t)size||rc)return config_error("file","cannot read complete file");
    if(memchr(config_json,0,read))return config_error("file","embedded NUL bytes are invalid");
    config_json[read]=0;config_json_size=read;
    if(strstr(config_json,"\\u0000"))return config_error("file","NUL string escapes are not supported");
    const char *end=NULL;
    config_document=cJSON_ParseWithLengthOpts(config_json,read+1,&end,1);
    if(!config_document){log_message("ERROR invalid JSON in %s near byte %zu",config_path,end?(size_t)(end-config_json):0);return -1;}
    if(!cJSON_IsObject(config_document))return config_error("file","top level must be a JSON object");
    enum {SETTING_COUNT=sizeof(config_settings)/sizeof(config_settings[0])};
    bool seen[SETTING_COUNT]={false};cJSON *item;
    cJSON_ArrayForEach(item,config_document){
        size_t i;for(i=0;i<SETTING_COUNT;i++)if(!strcmp(item->string,config_settings[i].name))break;
        if(i==SETTING_COUNT)return config_error(item->string,"unknown setting");
        if(seen[i])return config_error(item->string,"duplicate setting");seen[i]=true;
        const config_setting *setting=&config_settings[i];
        double v=item->valuedouble;
        switch(setting->kind){
        case CFG_U32:
            if(!cJSON_IsNumber(item)||!isfinite(v)||v<0||v>UINT_MAX||floor(v)!=v)return config_error(item->string,"expected unsigned integer (0..4294967295)");
            *(unsigned int*)setting->target=(unsigned int)v;break;
        case CFG_U64:
            if(!cJSON_IsNumber(item)||!isfinite(v)||v<0||v>9007199254740991.0||floor(v)!=v)return config_error(item->string,"expected nonnegative exact integer");
            *(uint64_t*)setting->target=(uint64_t)v;break;
        case CFG_INT:
            if(!cJSON_IsNumber(item)||!isfinite(v)||v<INT_MIN||v>INT_MAX||floor(v)!=v)return config_error(item->string,"expected signed 32-bit integer");
            *(int*)setting->target=(int)v;break;
        case CFG_BOOL:
            if(!cJSON_IsBool(item))return config_error(item->string,"expected true or false");
            *(bool*)setting->target=cJSON_IsTrue(item);break;
        case CFG_TEXT_NULL:
            if(cJSON_IsNull(item)){*(const char**)setting->target=NULL;break;}
            /* fall through */
        case CFG_TEXT:
            if(!cJSON_IsString(item)||!item->valuestring[0])return config_error(item->string,"expected nonempty string");
            *(const char**)setting->target=item->valuestring;break;
        case CFG_GAIN_MODE:
            if(!cJSON_IsString(item)||strcmp(item->valuestring,"manual"))return config_error(item->string,"supported value: manual");
            *(bladerf_gain_mode*)setting->target=BLADERF_GAIN_MGC;break;
        case CFG_FORMAT:
            if(cJSON_IsString(item)&&!strcmp(item->valuestring,"SC16_Q11_META"))
                *(bladerf_format*)setting->target=BLADERF_FORMAT_SC16_Q11_META;
            else if(cJSON_IsString(item)&&!strcmp(item->valuestring,"SC8_Q7_META"))
                *(bladerf_format*)setting->target=BLADERF_FORMAT_SC8_Q7_META;
            else return config_error(item->string,"supported: SC16_Q11_META or SC8_Q7_META (both preserve timestamps)");
            break;
        }
    }
    for(size_t i=0;i<SETTING_COUNT;i++)if(!seen[i])return config_error(config_settings[i].name,"missing required setting");
    /* Relative output paths are relative to the JSON, independent of launch cwd. */
    char candidate[MAX_PATH];const char *root=output_root_directory;
    if(root[0]!='/'&&root[0]!='\\'&&!(root[0]&&root[1]==':')){
        char parent[MAX_PATH];strcpy(parent,config_path);char *slash=strrchr(parent,'\\');if(slash)*slash=0;
        if(snprintf(candidate,sizeof(candidate),"%s/%s",parent,root)>=(int)sizeof(candidate))return config_error("output_root_directory","path too long");
        root=candidate;
    }
    DWORD n=GetFullPathNameA(root,MAX_PATH,resolved_output_root,NULL);
    if(!n||n>=MAX_PATH)return config_error("output_root_directory","path too long or invalid");
    output_root_directory=resolved_output_root;
    log_message("CONFIG loaded: %s (%u settings)",config_path,(unsigned int)SETTING_COUNT);
    return 0;
}
static int validate_config(void){
    sample_is_8bit=(sample_format==BLADERF_FORMAT_SC8_Q7_META);
    if(start_frequency_hz<70000000||stop_frequency_hz>6000000000ULL||stop_frequency_hz<=start_frequency_hz)return config_error("start_frequency_hz/stop_frequency_hz","require 70000000 <= start < stop <= 6000000000");
    if(!first_segment_width_hz||!segment_width_hz)return config_error("segment widths","must be positive");
    if(!sample_rate_hz||sample_rate_hz>61440000||!analog_bandwidth_hz||analog_bandwidth_hz>56000000||analog_bandwidth_hz>sample_rate_hz||segment_width_hz>analog_bandwidth_hz||first_segment_width_hz>analog_bandwidth_hz)return config_error("bandwidth/sample_rate_hz","require useful widths <= analog bandwidth <= sample rate <= 61440000; analog bandwidth <= 56000000");
    if(rx_channel_index!=0)return config_error("rx_channel_index","this RX_X1 capture supports RX1 only (index 0)");
    if(!spectrum_grid_hz||start_frequency_hz%spectrum_grid_hz||stop_frequency_hz%spectrum_grid_hz||first_segment_width_hz%spectrum_grid_hz||segment_width_hz%spectrum_grid_hz)return config_error("spectrum_grid_hz","must be positive and divide the RF boundaries and widths exactly");
    if(first_segment_width_hz!=segment_width_hz)return config_error("first_segment_width_hz","must equal segment_width_hz (uniform segments required for overlap planning)");
    if(segment_step_hz){
        if(segment_step_hz%spectrum_grid_hz)return config_error("segment_step_hz","must divide the spectrum grid exactly");
        if(segment_step_hz>segment_width_hz||2*segment_step_hz<=segment_width_hz)return config_error("segment_step_hz","require segment_width_hz/2 < segment_step_hz <= segment_width_hz (pairwise RF overlap)");
    }
    if(fft_size<2||fft_size>1048576||(fft_size&(fft_size-1))||!fft_hop_samples||fft_hop_samples>fft_size)return config_error("fft_size/fft_hop_samples","FFT must be a power of two in 2..1048576; hop must be in 1..FFT size");
    uint64_t count=(uint64_t)sample_rate_hz*capture_duration_ms/1000;
    uint64_t warmup=(uint64_t)sample_rate_hz*warmup_duration_ms/1000;
    uint64_t maximum=count>warmup?count:warmup;
    if(count<fft_size||(uint64_t)sample_rate_hz*capture_duration_ms%1000||maximum>SIZE_MAX/(2*sizeof(int16_t)))return config_error("capture_duration_ms/warmup_duration_ms","capture must have an integer number of samples, cover FFT size and fit in memory");
    if(!capture_max_attempts||!reopen_after_failed_attempts||!timeout_ms||!read_chunk_samples||!stream_buffer_samples||stream_buffer_samples%1024||!stream_num_transfers||stream_num_buffers<=stream_num_transfers)return config_error("stream/retry settings","positive sizes required; stream_buffer_samples multiple of 1024; buffers > transfers");
    if(strlen(output_root_directory)+strlen(output_directory_prefix)+64>=256)return config_error("output paths","combined directory path is too long");
    if(strpbrk(output_directory_prefix,"<>:\"/\\|?*")||strchr(output_directory_prefix,'\n')||strchr(output_directory_prefix,'\r'))return config_error("output_directory_prefix","must be a file name prefix, without path separators or reserved characters");
    return 0;
}

/* WinUSB normally serializes bulk requests in its kernel queue. RAW_IO lets
 * libusb 1.0.30 submit them directly. Obtain the public backend handle; no
 * driver installation, firmware update or private libbladeRF structures. */
static int configure_usb_io(struct bladerf *dev) {
    if(!enable_usb_raw_io)return 0;
    struct bladerf_backendinfo info={0};
    struct bladerf_devinfo di={0};
    if(check(bladerf_get_devinfo(dev,&di),"Query USB backend")<0)return -1;
    if(di.backend!=BLADERF_BACKEND_LIBUSB){log_message("WARNING RAW_IO unavailable on backend %d",di.backend);return 0;}
    HMODULE usb=GetModuleHandleA("libusb-1.0.dll");
    typedef int (__cdecl *query_fn)(void*,uint8_t);
    typedef int (__cdecl *set_fn)(void*,uint8_t,int);
    query_fn query=usb?(query_fn)(void*)GetProcAddress(usb,"libusb_endpoint_supports_raw_io"):NULL;
    query_fn max_size=usb?(query_fn)(void*)GetProcAddress(usb,"libusb_get_max_raw_io_transfer_size"):NULL;
    set_fn set=usb?(set_fn)(void*)GetProcAddress(usb,"libusb_endpoint_set_raw_io"):NULL;
    if(!query||!set||!max_size){log_message("WARNING RAW_IO requires libusb 1.0.30 or newer; rebuild using build.ps1");return 0;}
    if(check(bladerf_get_backendinfo(dev,&info),"Query USB handle")<0)return -1;
    if(info.handle_count!=1||!info.handle){log_message("ERROR unexpected USB backend handle count=%d",info.handle_count);return -1;}
    const uint8_t endpoint=0x81; /* bladeRF RX sample endpoint */
    int supported=query(info.handle,endpoint);
    if(supported!=1){log_message("WARNING USB driver does not provide RAW_IO (result=%d)",supported);return 0;}
    int maximum=max_size(info.handle,endpoint);
    uint64_t transfer_bytes=(uint64_t)stream_buffer_samples*4;
    if(maximum<=0||transfer_bytes>(uint64_t)maximum){
        log_message("ERROR RAW_IO max transfer=%d bytes; configured transfer=%" PRIu64 " bytes",maximum,transfer_bytes);return -1;
    }
    int rc=set(info.handle,endpoint,1);
    if(rc<0){log_message("ERROR enabling WinUSB RAW_IO: libusb error %d",rc);return -1;}
    log_message("WinUSB RAW_IO ENABLED endpoint=0x%02x max_transfer=%d bytes",endpoint,maximum);
    return 1;
}

/* Приём в int16 I,Q (Q11). Для SC8_Q7_META принимаем по USB 8 бит (вдвое меньше
 * трафика — быстрее и меньше оверранов) и сразу расширяем Q7->Q11 (x16), так что
 * весь остальной тракт (headroom, PSD, запись на диск, анализ) не меняется. */
static int receive(struct bladerf *dev, int16_t *data, uint64_t count,
                   uint64_t *first_timestamp, bool require_contiguous)
{
    uint64_t offset = 0, expected_timestamp = 0;
    int8_t *chunk8 = NULL;
    if (sample_is_8bit) {
        chunk8 = malloc((size_t)read_chunk_samples * 2);  /* 2 байта на отсчёт (I,Q int8) */
        if (!chunk8) { log_message("ERROR allocating 8-bit receive chunk"); return -1; }
    }
    while (offset < count) {
        struct bladerf_metadata meta = {0};
        unsigned int n = (unsigned int)((count - offset > read_chunk_samples)
                                      ? read_chunk_samples : count - offset);
        meta.flags = BLADERF_META_FLAG_RX_NOW;
        void *destination = sample_is_8bit ? (void *)chunk8
                                           : (void *)(data + 2 * (size_t)offset);
        if (check(bladerf_sync_rx(dev, destination, n, &meta, timeout_ms), "Receive IQ") < 0) {
            free(chunk8); return -1;
        }
        if (meta.actual_count == 0 || meta.actual_count > n ||
            (require_contiguous && ((meta.status & (BLADERF_META_STATUS_OVERRUN |
                                                   BLADERF_META_STATUS_UNDERRUN)) ||
            meta.actual_count != n ||
            (offset != 0 && meta.timestamp != expected_timestamp)))) {
            log_message("ERROR Discontinuous IQ: status=0x%x, samples=%u/%u, "
                    "timestamp=%" PRIu64 ", expected=%" PRIu64,
                    meta.status, meta.actual_count, n, meta.timestamp,
                    expected_timestamp);
            free(chunk8); return -1;
        }
        if (sample_is_8bit) {   /* Q7 (±128) -> Q11 (±2048): ровно x16, пороги/нормировка не меняются */
            int16_t *out = data + 2 * (size_t)offset;
            for (unsigned int k = 0; k < meta.actual_count * 2u; k++)
                out[k] = (int16_t)((int)chunk8[k] << 4);
        }
        if (offset == 0) *first_timestamp = meta.timestamp;
        expected_timestamp = meta.timestamp + meta.actual_count;
        offset += meta.actual_count;
    }
    free(chunk8);
    return 0;
}


/* Welch: periodic Hann, complex FFT, two-sided PSD in linear FS^2/Hz.
 * Interpolate LINEAR power onto an absolute 1 kHz grid before converting to dB.
 * Frequency samples are bin centres: start + (index+0.5)*grid. */
typedef struct {double re,im;} fft_complex;
static void fft(fft_complex *a,unsigned int n) {
    unsigned int i,j=0,len;
    const double pi=3.14159265358979323846;
    for(i=1;i<n;i++){
        unsigned int bit=n>>1;for(;j&bit;bit>>=1)j^=bit;j^=bit;
        if(i<j){fft_complex t=a[i];a[i]=a[j];a[j]=t;}
    }
    for(len=2;len<=n;len<<=1){
        double angle=-2*pi/len,wr0=cos(angle),wi0=sin(angle);
        for(i=0;i<n;i+=len){
            double wr=1,wi=0;
            for(j=0;j<len/2;j++){
                fft_complex u=a[i+j],b=a[i+j+len/2];
                double vr=b.re*wr-b.im*wi,vi=b.re*wi+b.im*wr;
                a[i+j].re=u.re+vr;a[i+j].im=u.im+vi;
                a[i+j+len/2].re=u.re-vr;a[i+j+len/2].im=u.im-vi;
                double next=wr*wr0-wi*wi0;wi=wr*wi0+wi*wr0;wr=next;
            }
        }
    }
}
static int write_spectrum(const char *path,const int16_t *iq,uint64_t count,
                          uint64_t low,uint64_t high,uint64_t center,
                          unsigned int rate,FILE *stitched) {
    fft_complex *work=malloc(fft_size*sizeof(*work));
    double *power=calloc(fft_size,sizeof(*power)),*window=malloc(fft_size*sizeof(*window));
    FILE *file=NULL;int result=-1;unsigned int frames=0;bool created=false;
    double sum_window_squared=0;
    if(!work||!power||!window){log_message("ERROR allocating FFT memory");goto done;}
    for(unsigned int i=0;i<fft_size;i++){
        window[i]=0.5-0.5*cos(2*3.14159265358979323846*i/fft_size);
        sum_window_squared+=window[i]*window[i];
    }
    /* IQ-коррекция (как Airspy HF+): по всему сегменту (стационарен) оцениваем DC-смещение
     * и рассогласование амплитуды/фазы I/Q, затем применяем при построении окон Welch в
     * double. Убирает спайк в ЦЕНТРЕ чанка (DC/LO-утечка) и ЗЕРКАЛЬНЫЕ образы. Коррекция
     * power-preserving к 1-му порядку (I*=1+a, Q*=1-a) → калибровка мощности PSD сохраняется.
     * Формула per-sample как у Airspy: I'=(1+a)(Ic+p*Qc), Q'=(1-a)(Qc+p*Ic). */
    double iq_mI=0,iq_mQ=0,iq_p=0,iq_a=0;
    if(correct_iq&&count>0){
        double sI=0,sQ=0;
        for(uint64_t i=0;i<count;i++){sI+=iq[2*i];sQ+=iq[2*i+1];}
        iq_mI=sI/(double)count;iq_mQ=sQ/(double)count;
        double pI2=0,pQ2=0,pIQ=0;
        for(uint64_t i=0;i<count;i++){
            double I=iq[2*i]-iq_mI,Q=iq[2*i+1]-iq_mQ;
            pI2+=I*I;pQ2+=Q*Q;pIQ+=I*Q;
        }
        double denom=pI2+pQ2;
        if(denom>0){
            iq_p=-pIQ/denom;                 /* фаза: убрать корреляцию I·Q */
            iq_a=(pQ2-pI2)/(2.0*denom);      /* амплитуда: уравнять мощности I,Q */
            if(iq_p>0.2)iq_p=0.2;else if(iq_p<-0.2)iq_p=-0.2;   /* страховочный кламп */
            if(iq_a>0.2)iq_a=0.2;else if(iq_a<-0.2)iq_a=-0.2;
        }
        log_message("IQ-correct: DC=(%.1f,%.1f) phase=%.5f amp=%.5f",iq_mI,iq_mQ,iq_p,iq_a);
    }
    for(uint64_t offset=0;offset+fft_size<=count;offset+=fft_hop_samples){
        for(unsigned int i=0;i<fft_size;i++){
            double I=iq[2*(offset+i)],Q=iq[2*(offset+i)+1];
            if(correct_iq){
                double Ic=I-iq_mI,Qc=Q-iq_mQ;
                I=(1.0+iq_a)*(Ic+iq_p*Qc);
                Q=(1.0-iq_a)*(Qc+iq_p*Ic);
            }
            work[i].re=I*(window[i]/2048.0);
            work[i].im=Q*(window[i]/2048.0);
        }
        fft(work,fft_size);
        for(unsigned int i=0;i<fft_size;i++)power[i]+=work[i].re*work[i].re+work[i].im*work[i].im;
        ++frames;
    }
    if(!frames){log_message("ERROR not enough samples for Welch FFT");goto done;}
    double scale=1.0/(frames*(double)rate*sum_window_squared);
    file=fopen(path,"wbx");if(!file){log_message("ERROR creating %s",path);goto done;}created=true;
    for(uint64_t f=low;f<high;f+=spectrum_grid_hz){
        double offset=(double)f+0.5*spectrum_grid_hz-(double)center;
        double bin=offset*fft_size/rate;
        if(bin<0)bin+=fft_size;
        unsigned int a=(unsigned int)floor(bin),b=(a+1)%fft_size;
        double fraction=bin-a;
        float db=(float)(10*log10(fmax((power[a]*(1-fraction)+power[b]*fraction)*scale,1e-30)));
        if(fwrite(&db,sizeof(db),1,file)!=1||fwrite(&db,sizeof(db),1,stitched)!=1){log_message("ERROR writing spectrum");goto done;}
    }
    {int rc=fclose(file);file=NULL;if(rc){log_message("ERROR closing spectrum");goto done;}}
    log_message("Welch frames=%u FFT=%u resolution=%.3f Hz; cropped bins=%" PRIu64,
                frames,fft_size,(double)rate/fft_size,(high-low)/spectrum_grid_hz);
    result=0;
done:
    if(file)fclose(file);
    if(result&&created)remove(path);
    free(work);free(power);free(window);return result;
}
/* Segment plan with optional RF overlap. Coverage advances by segment_step_hz
 * (0 => segment_width_hz: edge-to-edge, no overlap). Each segment writes its full
 * segment_width_hz band (clamped to stop) centred on its own written range; with
 * step < width adjacent segments OVERLAP by (width-step) so the stitcher can blend
 * seams instead of butting two filter-edge measurements together. Uniform segments
 * (first_segment_width_hz == segment_width_hz, enforced in validate_config). */
static uint64_t segment_step(void) {
    return segment_step_hz?segment_step_hz:segment_width_hz;
}
static bool plan_segment(unsigned int index,uint64_t *plow,uint64_t *phigh,uint64_t *pcenter) {
    uint64_t low=start_frequency_hz+(uint64_t)index*segment_step();
    if(low>=stop_frequency_hz)return false;
    uint64_t high=stop_frequency_hz-low<segment_width_hz?stop_frequency_hz:low+segment_width_hz;
    if(plow)*plow=low;if(phigh)*phigh=high;if(pcenter)*pcenter=low+(high-low)/2;
    return true;
}
static unsigned int segment_count(void) {
    unsigned int n=0;uint64_t low,high,center;
    while(plan_segment(n,&low,&high,&center)){n++;if(high>=stop_frequency_hz)break;}
    return n;
}
static void print_plan(void) {
    unsigned int total=segment_count();uint64_t low,high,center,written=0;
    for(unsigned int index=0;index<total;index++){
        plan_segment(index,&low,&high,&center);written+=(high-low)/spectrum_grid_hz;
        printf("%03u [%.6f, %.6f) MHz center=%.6f MHz crop_left=%.6f MHz crop_right=%.6f MHz\n",
               index+1,low/1e6,high/1e6,center/1e6,
               (sample_rate_hz-(high-low))/2e6,(sample_rate_hz-(high-low))/2e6);
    }
    printf("Segments=%u step=%" PRIu64 " Hz width=%" PRIu64 " Hz overlap=%" PRIu64 " Hz grid=%u Hz grid_bins=%" PRIu64 " written_bins=%" PRIu64 "\n",
           total,segment_step(),segment_width_hz,segment_width_hz-segment_step(),spectrum_grid_hz,
           (stop_frequency_hz-start_frequency_hz)/spectrum_grid_hz,written);
}
static unsigned int iq_peak_component(const int16_t *iq,uint64_t count,uint64_t *rails) {
    unsigned int peak=0;*rails=0;
    for(uint64_t i=0;i<count*2;i++){
        int value=iq[i];unsigned int magnitude=(unsigned int)(value<0?-value:value);
        if(magnitude>peak)peak=magnitude;
        if(value<=-2048||value>=2047)++*rails;
    }
    return peak;
}
static int self_test(void) {
    /* Exact-bin complex tone must appear at positive RF offset and preserve PSD integral. */
    int16_t *iq=malloc((size_t)fft_size*2*sizeof(*iq));
    fft_complex *work=calloc(fft_size,sizeof(*work));double energy=0,sum=0;
    if(!iq||!work){free(iq);free(work);return EXIT_FAILURE;}
    const unsigned int tone=fft_size/16+1;
    for(unsigned int i=0;i<fft_size;i++){
        double phase=2*3.14159265358979323846*tone*i/fft_size;
        iq[2*i]=(int16_t)lround(1024*cos(phase));iq[2*i+1]=(int16_t)lround(1024*sin(phase));
        work[i].re=iq[2*i]/2048.0;work[i].im=iq[2*i+1]/2048.0;
        energy+=work[i].re*work[i].re+work[i].im*work[i].im;
    }
    fft(work,fft_size);unsigned int peak=0;double maximum=0;
    for(unsigned int i=0;i<fft_size;i++){
        double p=work[i].re*work[i].re+work[i].im*work[i].im;sum+=p;
        if(p>maximum){maximum=p;peak=i;}
    }
    int ok=peak==tone && fabs(sum/fft_size-energy)<energy*1e-8;
    {const int16_t rail_test[]={-2048,2047,-1024,1024};uint64_t rails=0;
     ok=ok&&iq_peak_component(rail_test,2,&rails)==2048&&rails==2;
     ok=ok&&iq_peak_component(iq,fft_size,&rails)<=1024&&rails==0;}
    unsigned int n=segment_count();uint64_t last=0,written=0,covered=start_frequency_hz;bool contiguous=true;
    for(unsigned int index=0;index<n;index++){
        uint64_t low,high,center;plan_segment(index,&low,&high,&center);
        if(low>covered)contiguous=false;                 /* дыра в покрытии */
        written+=(high-low)/spectrum_grid_hz;
        if(high>covered)covered=high;last=high;
    }
    uint64_t span=stop_frequency_hz-start_frequency_hz,step=segment_step();
    uint64_t expected_segments=span<=segment_width_hz?1:1+(span-segment_width_hz+step-1)/step;
    ok=ok&&n==expected_segments&&last==stop_frequency_hz&&contiguous&&covered==stop_frequency_hz&&written>=span/spectrum_grid_hz;
    log_message("SELF TEST %s: FFT positive-frequency tone=%u; Parseval; %u segments; %" PRIu64 " written bins (overlap=%" PRIu64 " Hz)",ok?"PASS":"FAIL",peak,n,written,segment_width_hz-step);
    free(iq);free(work);return ok?EXIT_SUCCESS:EXIT_FAILURE;
}

int main(int argc,char **argv) {
    QueryPerformanceFrequency(&timer_frequency);QueryPerformanceCounter(&timer_start);
    setvbuf(stderr,NULL,_IONBF,0);
    unsigned int limit=UINT_MAX;const char *requested_config=NULL;
    bool plan_only=false,test_only=false,repeat=false;int fixed_gain=INT_MIN;
    for(int i=1;i<argc;i++){
        if(!strcmp(argv[i],"--config")&&i+1<argc)requested_config=argv[++i];
        else if(!strcmp(argv[i],"--plan"))plan_only=true;
        else if(!strcmp(argv[i],"--self-test"))test_only=true;
        else if(!strcmp(argv[i],"--repeat"))repeat=true;
        else if(!strcmp(argv[i],"--limit")&&i+1<argc){char *end;errno=0;unsigned long v=strtoul(argv[++i],&end,10);if(errno||!argv[i][0]||argv[i][0]=='-'||*end||v==0||v>UINT_MAX){fprintf(stderr,"Invalid --limit\n");return EXIT_FAILURE;}limit=(unsigned int)v;}
        else if(!strcmp(argv[i],"--fixed-gain")&&i+1<argc){char *end;errno=0;long v=strtol(argv[++i],&end,10);if(errno||!argv[i][0]||*end){fprintf(stderr,"Invalid --fixed-gain\n");return EXIT_FAILURE;}fixed_gain=(int)v;}
        else{fprintf(stderr,"Usage: capture_iq.exe [--config PATH] [--plan | --self-test | --limit N] [--fixed-gain dB] [--repeat]\n");return EXIT_FAILURE;}
    }
    SetConsoleCtrlHandler(console_ctrl_handler,TRUE);
    if(plan_only&&test_only){log_message("ERROR choose --plan or --self-test");return EXIT_FAILURE;}
    if(load_config(requested_config)<0||validate_config()<0)return EXIT_FAILURE;
    if(plan_only){print_plan();return EXIT_SUCCESS;}
    if(test_only)return self_test();
    struct bladerf *dev=NULL;

    const bladerf_channel channel=BLADERF_CHANNEL_RX(rx_channel_index);
    int result=EXIT_FAILURE;bool enabled=false,complete_segment=false,raw_created=false,psd_created=false;
    FILE *manifest=NULL,*output=NULL,*stitched=NULL;int16_t *samples=NULL;
    char directory[256],metadata_directory[MAX_PATH],run_prefix[256],manifest_path[512],raw_path[512]="",psd_path[512]="",log_path[512];
    uint64_t count=(uint64_t)sample_rate_hz*capture_duration_ms/1000;
    uint64_t warmup=(uint64_t)sample_rate_hz*warmup_duration_ms/1000;
    uint64_t allocation=count>warmup?count:warmup;
    unsigned int rate=0,bandwidth=0,completed=0;
    uint64_t committed_bins=0;
    SYSTEMTIME wall;GetLocalTime(&wall);
    snprintf(run_prefix,sizeof(run_prefix),"%s_%04u%02u%02u_%02u%02u%02u_%03u_%lu",output_directory_prefix,
             wall.wYear,wall.wMonth,wall.wDay,wall.wHour,wall.wMinute,wall.wSecond,wall.wMilliseconds,(unsigned long)GetCurrentProcessId());
    if(_mkdir(output_root_directory)&&errno!=EEXIST){perror(output_root_directory);return result;}
    strcpy(directory,output_root_directory);
    strcpy(metadata_directory,config_path);
    char *config_separator=strrchr(metadata_directory,'\\');
    if(config_separator)*config_separator=0;
    if(strlen(metadata_directory)+sizeof("/metadata")>sizeof(metadata_directory)){log_message("ERROR metadata path too long");return result;}
    strcat(metadata_directory,"/metadata");
    if(_mkdir(metadata_directory)&&errno!=EEXIST){perror(metadata_directory);return result;}
    snprintf(log_path,sizeof(log_path),"%s/%s.capture.log",directory,run_prefix);
    log_file=fopen(log_path,"wx");if(!log_file){perror(log_path);return result;}
    char settings_path[512];snprintf(settings_path,sizeof(settings_path),"%s/%s.capture_iq.json",metadata_directory,run_prefix);
    FILE *settings_file=fopen(settings_path,"wbx");
    if(!settings_file){log_message("ERROR saving config snapshot");goto cleanup;}
    size_t settings_written=fwrite(config_json,1,config_json_size,settings_file);
    int settings_closed=fclose(settings_file);
    if(settings_written!=config_json_size||settings_closed){log_message("ERROR writing config snapshot");goto cleanup;}
    log_message("CONFIG loaded: %s; snapshot=%s",config_path,settings_path);
    log_message("START sweep %.3f..%.3f MHz segments=%u capture=%u ms raw_iq=%s USB_format=%s",start_frequency_hz/1e6,stop_frequency_hz/1e6,segment_count(),capture_duration_ms,save_raw_iq?"yes":"no",sample_is_8bit?"SC8_Q7 8-bit (expanded to Q11)":"SC16_Q11 16-bit");
    log_message("Output=%s; raw estimate=%.2f GiB; PSD grid=%u Hz",directory,
                fmin(segment_count(),limit)*count*4.0/(1024*1024*1024),spectrum_grid_hz);
    if(high_process_priority){
        if(!SetPriorityClass(GetCurrentProcess(),HIGH_PRIORITY_CLASS))log_message("WARNING priority boost failed: Windows error %lu",(unsigned long)GetLastError());
        else log_message("Process priority HIGH (including USB worker threads)");
    }
    double stage=seconds_now();
    if(check(bladerf_open(&dev,device_identifier),"Open bladeRF")<0)goto cleanup;
    struct bladerf_serial device_serial={0};
    if(check(bladerf_get_serial_struct(dev,&device_serial),"Read device serial")<0)goto cleanup;
    log_message("Open device %.3f s; board=%s",seconds_now()-stage,bladerf_get_board_name(dev));
    if(strcmp(bladerf_get_board_name(dev),"bladerf2")||bladerf_device_speed(dev)!=BLADERF_DEVICE_SPEED_SUPER){log_message("ERROR requires bladeRF 2.0 and USB 3 SuperSpeed");goto cleanup;}
    if(check(bladerf_set_sample_rate(dev,channel,sample_rate_hz,&rate),"Set sample rate")<0||
       check(bladerf_set_bandwidth(dev,channel,analog_bandwidth_hz,&bandwidth),"Set bandwidth")<0||
       check(bladerf_set_gain_mode(dev,channel,gain_mode),"Set gain mode")<0)goto cleanup;
    if(rate!=sample_rate_hz||bandwidth<segment_width_hz){log_message("ERROR actual rate=%u bandwidth=%u",rate,bandwidth);goto cleanup;}
    /* Gain limits depend on RF frequency. Clamp once to their intersection,
     * never independently at each tuning (which changes measured levels). */
    int sweep_gain=rx_gain_db;
    double common_min=-1e9,common_max=1e9;
    for(unsigned int index=0;index<segment_count();index++){
        uint64_t low,high,center;plan_segment(index,&low,&high,&center);
        const struct bladerf_range *range=NULL;
        if(check(bladerf_set_frequency(dev,channel,center),"Gain preflight tune")<0||
           check(bladerf_get_gain_range(dev,channel,&range),"Gain preflight range")<0)goto cleanup;
        common_min=fmax(common_min,range->min*range->scale);
        common_max=fmin(common_max,range->max*range->scale);
    }
    if(fixed_gain!=INT_MIN)sweep_gain=fixed_gain;
    else if(clamp_gain_to_device_max&&sweep_gain>common_max)sweep_gain=(int)floor(common_max);
    if(sweep_gain<common_min||sweep_gain>common_max){
        log_message("ERROR requested gain %d dB; common sweep range %.3f..%.3f dB",rx_gain_db,common_min,common_max);
        goto cleanup;
    }
    log_message("Fixed sweep gain requested=%d selected=%d dB; common range %.3f..%.3f dB",rx_gain_db,sweep_gain,common_min,common_max);
    samples=malloc((size_t)allocation*2*sizeof(*samples));if(!samples){log_message("ERROR allocating IQ buffer");goto cleanup;}
    memset(samples,0,(size_t)allocation*2*sizeof(*samples));
    /* Measure the actual ADC samples before recording. One gain is used for
     * every tuning: never AGC per block, never rescale IQ/PSD afterwards.
     * A half-scale component peak leaves about 6 dB of ADC headroom. */
    bool gain_verified=false;
    if(fixed_gain!=INT_MIN){
        log_message("HEADROOM skipped: fixed recording gain=%d dB (--fixed-gain) across all %u tunings",sweep_gain,segment_count());
        gain_verified=true;
    }
    else log_message("HEADROOM preflight: test every tuning, target IQ component peak <= 1024/2048");
    while(!gain_verified){
        unsigned int worst_peak=0;bool overloaded=false;
        for(unsigned int index=0;index<segment_count();index++){
            uint64_t low,high,center,timestamp=0,rails=0;plan_segment(index,&low,&high,&center);
            if(check(bladerf_set_frequency(dev,channel,center),"Headroom tune")<0||
               check(bladerf_set_gain(dev,channel,sweep_gain),"Headroom gain")<0)goto cleanup;
            if(configure_usb_io(dev)<0)goto cleanup;
            if(check(bladerf_sync_config(dev,BLADERF_RX_X1,sample_format,stream_num_buffers,stream_buffer_samples,stream_num_transfers,timeout_ms),"Headroom stream")<0||
               check(bladerf_enable_module(dev,channel,true),"Headroom enable")<0)goto cleanup;
            enabled=true;
            if(warmup&&receive(dev,samples,warmup,&timestamp,false)<0)goto cleanup;
            /* bladeRF applies pending gain when RX is enabled. Reading it
             * while disabled can return the PREVIOUS tuning's gain. */
            int measured_gain=0;
            if(check(bladerf_get_gain(dev,channel,&measured_gain),"Verify active headroom gain")<0)goto cleanup;
            if(measured_gain!=sweep_gain){log_message("ERROR active headroom gain actual=%d expected=%d",measured_gain,sweep_gain);goto cleanup;}
            if(receive(dev,samples,count,&timestamp,true)<0)goto cleanup;
            if(check(bladerf_enable_module(dev,channel,false),"Headroom disable")<0)goto cleanup;
            enabled=false;
            unsigned int peak=iq_peak_component(samples,count,&rails);
            if(peak>worst_peak)worst_peak=peak;
            log_message("HEADROOM block=%u/%u gain=%d peak=%u/2048 rail_components=%" PRIu64,index+1,segment_count(),sweep_gain,peak,rails);
            if(peak>1024){overloaded=true;break;}
        }
        if(!overloaded){gain_verified=true;break;}
        int lower_gain=sweep_gain-6;
        if(lower_gain<ceil(common_min))lower_gain=(int)ceil(common_min);
        if(lower_gain>=sweep_gain){log_message("ERROR input too strong even at minimum common gain; use RF attenuation");goto cleanup;}
        log_message("HEADROOM peak=%u: reduce gain for ENTIRE sweep %d -> %d dB and recheck all tunings",worst_peak,sweep_gain,lower_gain);
        sweep_gain=lower_gain;
    }
    if(fixed_gain==INT_MIN)log_message("HEADROOM PASS: fixed recording gain=%d dB across all %u tunings",sweep_gain,segment_count());
    {char gain_path[512];snprintf(gain_path,sizeof(gain_path),"%s/last_gain.txt",metadata_directory);
     FILE *gf=fopen(gain_path,"w");if(gf){fprintf(gf,"%d\n",sweep_gain);fclose(gf);}}
    char stitched_path[512],stitched_name[512];
    bool first_sweep=true;
    /* --repeat: keep the device open and record sweep after sweep until Ctrl+C,
     * giving each its own run_prefix so accumulate.py treats it as a new pass. */
    while(!stop_requested){
    if(!first_sweep){
        GetLocalTime(&wall);
        snprintf(run_prefix,sizeof(run_prefix),"%s_%04u%02u%02u_%02u%02u%02u_%03u_%lu",output_directory_prefix,
                 wall.wYear,wall.wMonth,wall.wDay,wall.wHour,wall.wMinute,wall.wSecond,wall.wMilliseconds,(unsigned long)GetCurrentProcessId());
        completed=0;committed_bins=0;
    }
    first_sweep=false;
    snprintf(manifest_path,sizeof(manifest_path),"%s/%s.manifest.jsonl",metadata_directory,run_prefix);
    manifest=fopen(manifest_path,"wx");if(!manifest){log_message("ERROR creating manifest");goto cleanup;}
    snprintf(stitched_name,sizeof(stitched_name),"%s.sweep.psd.f32",run_prefix);
    snprintf(stitched_path,sizeof(stitched_path),"%s/%s",directory,stitched_name);
    stitched=fopen(stitched_path,"wbx");if(!stitched){log_message("ERROR creating stitched PSD");goto cleanup;}
    cJSON *data_path_node=cJSON_CreateString(directory);
    char *data_path_json=data_path_node?cJSON_PrintUnformatted(data_path_node):NULL;
    cJSON_Delete(data_path_node);
    if(!data_path_json){log_message("ERROR encoding data directory");goto cleanup;}
    SYSTEMTIME utc_start;GetSystemTime(&utc_start);
    fprintf(manifest,"{\"type\":\"sweep\",\"version\":1,\"data_directory\":%s,\"start_hz\":%" PRIu64 ",\"stop_hz\":%" PRIu64 ",\"planned_segments\":%u,\"sample_rate_hz\":%u,\"analog_bandwidth_hz\":%u,\"duration_ms\":%u,\"fft_size\":%u,\"fft_hop\":%u,\"window\":\"periodic_hann\",\"grid_hz\":%u,\"stitched_psd_file\":\"%s\",\"psd_dtype\":\"float32_le\",\"psd_unit\":\"dBFS/Hz\",\"iq_dtype\":\"int16_le_interleaved_iq_sc16q11\",\"frequency_rule\":\"start_hz+(index+0.5)*grid_hz\",\"interval_rule\":\"[start_hz,stop_hz)\",\"simultaneous\":false,\"utc_start\":\"%04u-%02u-%02uT%02u:%02u:%02u.%03uZ\"}\n",
        data_path_json,start_frequency_hz,stop_frequency_hz,segment_count(),rate,bandwidth,capture_duration_ms,fft_size,fft_hop_samples,spectrum_grid_hz,stitched_name,
        utc_start.wYear,utc_start.wMonth,utc_start.wDay,utc_start.wHour,utc_start.wMinute,utc_start.wSecond,utc_start.wMilliseconds);
    cJSON_free(data_path_json);
    fprintf(manifest,"{\"type\":\"receiver\",\"serial\":\"%s\",\"rx_channel_index\":%u}\n",device_serial.serial,rx_channel_index);
    fflush(manifest);
    for(unsigned int seg_index=0;seg_index<segment_count()&&completed<limit;seg_index++){
        if(stop_requested)break;
        uint64_t low,high,center,first_timestamp=0;plan_segment(seg_index,&low,&high,&center);
        int gain=sweep_gain,actual_gain=0;double segment_start=seconds_now();
        char raw_name[512],psd_name[512];complete_segment=false;raw_created=psd_created=false;
        snprintf(raw_name,sizeof(raw_name),"%s_%03u_%" PRIu64 "_%" PRIu64 ".sc16q11",run_prefix,completed+1,low,high);
        snprintf(psd_name,sizeof(psd_name),"%s_%03u_%" PRIu64 "_%" PRIu64 ".psd.f32",run_prefix,completed+1,low,high);
        snprintf(raw_path,sizeof(raw_path),"%s/%s",directory,raw_name);snprintf(psd_path,sizeof(psd_path),"%s/%s",directory,psd_name);
        log_message("SEGMENT %u/%u [%.6f,%.6f) MHz center=%.6f MHz",completed+1,segment_count(),low/1e6,high/1e6,center/1e6);
        stage=seconds_now();
        if(check(bladerf_set_frequency(dev,channel,center),"Tune")<0)goto cleanup;
        if(check(bladerf_set_gain(dev,channel,gain),"Set gain")<0)goto cleanup;
        log_message("Tune/gain %.3f s requested=%d selected=%d dB; crop each edge %.3f MHz",seconds_now()-stage,rx_gain_db,gain,(rate-(high-low))/2e6);
        SYSTEMTIME utc;double capture_elapsed=0;bool acquired=false,raw_io_active=false;
        for(unsigned int attempt=1;attempt<=capture_max_attempts;attempt++){
            if(attempt>1&&(attempt-1)%reopen_after_failed_attempts==0){
                log_message("Reopening device after %u failed attempts",attempt-1);
                bladerf_close(dev);dev=NULL;
                if(check(bladerf_open(&dev,device_identifier),"Reopen device")<0||
                   check(bladerf_set_frequency(dev,channel,center),"Retune after reopen")<0||
                   check(bladerf_set_sample_rate(dev,channel,sample_rate_hz,&rate),"Reset sample rate")<0||
                   check(bladerf_set_bandwidth(dev,channel,analog_bandwidth_hz,&bandwidth),"Reset bandwidth")<0||
                   check(bladerf_set_gain_mode(dev,channel,gain_mode),"Reset gain mode")<0||
                   check(bladerf_set_gain(dev,channel,gain),"Reset gain")<0)goto cleanup;
                if(rate!=sample_rate_hz||bandwidth<segment_width_hz){log_message("ERROR rate/bandwidth changed after reopen");goto cleanup;}
            }
            int usb_mode=configure_usb_io(dev);if(usb_mode<0)goto cleanup;raw_io_active=usb_mode==1;
            stage=seconds_now();
            /* Restart after each retune/retry: discard old RF-centre samples. */
            if(check(bladerf_sync_config(dev,BLADERF_RX_X1,sample_format,stream_num_buffers,stream_buffer_samples,stream_num_transfers,timeout_ms),"Configure stream")<0||
               check(bladerf_enable_module(dev,channel,true),"Enable RX")<0)goto cleanup;
            enabled=true;double enable_seconds=seconds_now()-stage;stage=seconds_now();
            if(warmup&&receive(dev,samples,warmup,&first_timestamp,false)<0)goto cleanup;
            if(check(bladerf_get_gain(dev,channel,&actual_gain),"Verify active recording gain")<0)goto cleanup;
            if(actual_gain!=gain){log_message("ERROR active gain=%d expected=%d",actual_gain,gain);goto cleanup;}
            double warmup_seconds=seconds_now()-stage;stage=seconds_now();
            GetSystemTime(&utc);capture_elapsed=seconds_now();
            acquired=receive(dev,samples,count,&first_timestamp,true)==0;
            double receive_seconds=seconds_now()-stage;
            if(check(bladerf_enable_module(dev,channel,false),"Disable RX")<0)goto cleanup;
            enabled=false;
            log_message("Configure/enable %.3f s attempt=%u/%u",enable_seconds,attempt,capture_max_attempts);
            log_message("Warmup %.3f s (%u ms discarded)",warmup_seconds,warmup_duration_ms);
            if(acquired)log_message("Receive %.3f s samples=%" PRIu64 " bytes=%" PRIu64 " timestamp=%" PRIu64,receive_seconds,count,count*4,first_timestamp);
            if(acquired)break;
            log_message("Discard interrupted acquisition; retry whole segment (never save discontinuous IQ)");
        }
        if(!acquired){log_message("ERROR segment failed after %u attempts",capture_max_attempts);goto cleanup;}
        {uint64_t rails=0;unsigned int peak=iq_peak_component(samples,count,&rails);
         log_message("IQ quality peak=%u/2048 rail_components=%" PRIu64,peak,rails);
         if(peak>1800){log_message("ERROR ADC headroom lost at %.6f MHz; segment rejected, lower rx_gain_db and repeat whole sweep",center/1e6);goto cleanup;}}
        stage=seconds_now();
        if(save_raw_iq){
            output=fopen(raw_path,"wbx");if(!output){log_message("ERROR creating %s",raw_path);goto cleanup;}raw_created=true;
            if(fwrite(samples,2*sizeof(*samples),(size_t)count,output)!=count){log_message("ERROR writing raw IQ (disk full?)");goto cleanup;}
            int rc=fclose(output);output=NULL;if(rc){log_message("ERROR closing raw IQ");goto cleanup;}
            log_message("Write IQ %.3f s %.2f MiB",seconds_now()-stage,count*4.0/1048576);stage=seconds_now();
        }
        if(write_spectrum(psd_path,samples,count,low,high,center,rate,stitched)<0)goto cleanup;
        psd_created=true;
        log_message("FFT/crop/write PSD %.3f s",seconds_now()-stage);
        if(fprintf(manifest,"{\"type\":\"segment\",\"index\":%u,\"start_hz\":%" PRIu64 ",\"stop_hz\":%" PRIu64 ",\"center_hz\":%" PRIu64 ",\"raw_start_hz\":%" PRIu64 ",\"raw_stop_hz\":%" PRIu64 ",\"crop_left_hz\":%" PRIu64 ",\"crop_right_hz\":%" PRIu64 ",\"gain_db\":%d,\"usb_raw_io\":%s,\"samples\":%" PRIu64 ",\"device_timestamp\":%" PRIu64 ",\"elapsed_capture_s\":%.6f,\"utc_capture\":\"%04u-%02u-%02uT%02u:%02u:%02u.%03uZ\",\"psd_bins\":%" PRIu64 ",\"psd_file\":\"%s\",\"iq_file\":%s%s%s}\n",
           completed+1,low,high,center,center-rate/2,center+rate/2,(rate-(high-low))/2,(rate-(high-low))/2,actual_gain,raw_io_active?"true":"false",count,first_timestamp,capture_elapsed,
           utc.wYear,utc.wMonth,utc.wDay,utc.wHour,utc.wMinute,utc.wSecond,utc.wMilliseconds,
           (high-low)/spectrum_grid_hz,psd_name,save_raw_iq?"\"":"",save_raw_iq?raw_name:"null",save_raw_iq?"\"":"")<0||fflush(manifest)){
            log_message("ERROR writing manifest");goto cleanup;
        }
        committed_bins+=(high-low)/spectrum_grid_hz;
        complete_segment=true;++completed;
        log_message("Segment complete %.3f s; sweep progress %u/%u",seconds_now()-segment_start,completed,segment_count());
    }
    {   /* finalize this sweep so the next one can start on the still-open device */
        bool sweep_ok=(completed==segment_count());
        if(stitched){
            if(fflush(stitched)||_chsize_s(_fileno(stitched),(__int64)(committed_bins*sizeof(float)))){log_message("ERROR finalizing stitched spectrum");sweep_ok=false;}
            if(fclose(stitched))sweep_ok=false;
            stitched=NULL;
        }
        if(manifest){
            if(fprintf(manifest,"{\"type\":\"summary\",\"completed_segments\":%u,\"complete\":%s,\"success\":%s,\"elapsed_s\":%.6f}\n",completed,completed==segment_count()?"true":"false",sweep_ok?"true":"false",seconds_now())<0)sweep_ok=false;
            if(fclose(manifest))sweep_ok=false;
            manifest=NULL;
        }
        result=sweep_ok?EXIT_SUCCESS:EXIT_FAILURE;
        log_message("%s sweep %u/%u output=%s",sweep_ok?"SWEEP DONE":"SWEEP FAILED",completed,segment_count(),directory);
    }
    if(!repeat||stop_requested)break;
    }   /* end --repeat while */
cleanup:
    /* Reached here with files still open means a sweep aborted mid-way. */
    if(stitched||manifest)result=EXIT_FAILURE;
    if(enabled&&dev)bladerf_enable_module(dev,channel,false);
    if(output)fclose(output);
    if(!complete_segment){if(raw_created)remove(raw_path);if(psd_created)remove(psd_path);}
    if(stitched){
        if(fflush(stitched)||_chsize_s(_fileno(stitched),(__int64)(committed_bins*sizeof(float)))){
            log_message("ERROR finalizing stitched spectrum");result=EXIT_FAILURE;
        }
        if(fclose(stitched))result=EXIT_FAILURE;
    }
    if(manifest){
        if(fprintf(manifest,"{\"type\":\"summary\",\"completed_segments\":%u,\"complete\":%s,\"success\":%s,\"elapsed_s\":%.6f}\n",completed,completed==segment_count()?"true":"false",result==EXIT_SUCCESS?"true":"false",seconds_now())<0)result=EXIT_FAILURE;
        if(fclose(manifest))result=EXIT_FAILURE;
    }
    free(samples);if(dev)bladerf_close(dev);
    log_message("%s completed=%u/%u elapsed=%.3f s output=%s",result==EXIT_SUCCESS?"DONE":"FAILED",completed,segment_count(),seconds_now(),directory);
    if(log_file)fclose(log_file);
    return result;
}






