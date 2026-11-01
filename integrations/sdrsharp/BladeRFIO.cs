using System.Reflection;
using System.Runtime.InteropServices;
using SDRSharp.Common;
using SDRSharp.Radio;
namespace SDRSharp.BladeRF;
internal static unsafe class Native
{
    const string Dll="sdrline-bladerf";
    static Native() {
        string dir=Path.Combine(Path.GetDirectoryName(typeof(Native).Assembly.Location)!,"native");
        NativeLibrary.Load(Path.Combine(dir,"brusb-1.0.dll"));
        NativeLibrary.SetDllImportResolver(typeof(Native).Assembly,(name,assembly,path)=>name==Dll ? NativeLibrary.Load(Path.Combine(dir,"bladeRF.dll")) : IntPtr.Zero);
    }
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_open")] internal static extern int Open(out IntPtr device, string? identifier);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_close")] internal static extern void Close(IntPtr device);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_set_frequency")] internal static extern int Frequency(IntPtr device,int channel,ulong value);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_set_sample_rate")] internal static extern int Rate(IntPtr device,int channel,uint value,out uint actual);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_set_bandwidth")] internal static extern int Bandwidth(IntPtr device,int channel,uint value,out uint actual);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_set_gain_mode")] internal static extern int Mode(IntPtr device,int channel,int value);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_set_gain")] internal static extern int Gain(IntPtr device,int channel,int value);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_get_gain_range")] internal static extern int GainRange(IntPtr device,int channel,out IntPtr range);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_sync_config")] internal static extern int Config(IntPtr device,int layout,int format,uint buffers,uint size,uint transfers,uint timeout);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_enable_module")] internal static extern int Enable(IntPtr device,int channel,[MarshalAs(UnmanagedType.I1)]bool enabled);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_sync_rx")] internal static extern int Rx(IntPtr device,short* samples,uint count,IntPtr metadata,uint timeout);
    [DllImport(Dll,CallingConvention=CallingConvention.Cdecl,EntryPoint="bladerf_strerror")] static extern IntPtr Error(int code);
    [StructLayout(LayoutKind.Sequential)] internal struct Range { public long Min,Max,Step;public float Scale; }
    internal static void Check(int code) { if(code<0) throw new IOException($"bladeRF: {Marshal.PtrToStringAnsi(Error(code))} ({code})"); }
}
public sealed unsafe class BladeRFIO : IFrontendController, IIQStreamController, ITunableSource,
    IConfigurationPanelProvider, IControlAwareObject, ISpectrumProvider, IDisposable
{
    const int Block=65536,Depth=128;
    readonly object lifecycle=new(),queue=new();
    readonly short[][] buffers=Enumerable.Range(0,Depth).Select(_=>new short[Block*2]).ToArray();
    IntPtr device; Thread? reader,consumer; SamplesAvailableDelegate? callback;
    volatile bool stopping,finished; int head,tail,available;
    uint rate=(uint)Utils.GetIntSetting("bladerf.rate",61400000);
    int gain=Utils.GetIntSetting("bladerf.gain",30);
    long frequency=430700000;
    ISharpControl? control; SynchronizationContext? context;UserControl? panel;Label? status;
    public string? LastError {get;private set;}
    public long SamplesReceived {get;private set;}
    static readonly object logLock=new();
    internal static void Log(string message) { lock(logLock) { try { File.AppendAllText(Path.Combine(AppContext.BaseDirectory,"bladerf.log"),$"{DateTime.Now:O} {message}\n"); } catch {} } }
    public bool CanTune=>true;
    public double Samplerate=>rate;
    public float UsableSpectrumRatio=>1f;
    public long MinimumTunableFrequency=>70000000;
    public long MaximumTunableFrequency=>6000000000;
    public long Frequency { get=>frequency; set { lock(lifecycle) { if(value<MinimumTunableFrequency||value>MaximumTunableFrequency) throw new ArgumentOutOfRangeException(nameof(value)); if(device!=IntPtr.Zero) Native.Check(Native.Frequency(device,0,(ulong)value));frequency=value; } } }
    public void SetControl(object value) {control=value as ISharpControl;context=SynchronizationContext.Current;}
    public void Open() {
        lock(lifecycle) {
            if(device!=IntPtr.Zero)return;
            Native.Check(Native.Open(out device,null));
            try {
                Native.Check(Native.Frequency(device,0,(ulong)frequency));
                Native.Check(Native.Rate(device,0,rate,out rate));
                Native.Check(Native.Bandwidth(device,0,Math.Min(rate,56000000),out uint bw));
                ApplyGain();
                Log($"OPEN frequency={frequency} rate={rate} bandwidth={bw} gain={gain}");
            } catch {Native.Close(device);device=IntPtr.Zero;throw;}
        }
    }
    void ApplyGain() {
        Native.Check(Native.Mode(device,0,1));
        Native.Check(Native.GainRange(device,0,out var ptr));var range=Marshal.PtrToStructure<Native.Range>(ptr);
        gain=Math.Clamp(gain,(int)range.Min,(int)range.Max);
        Native.Check(Native.Gain(device,0,gain));
    }
    public void Start(SamplesAvailableDelegate samplesAvailable) {
        lock(lifecycle) {
            if(reader!=null)throw new InvalidOperationException("bladeRF already started");Open();
            Native.Check(Native.Config(device,0,0,128,262144,32,2000));
            Native.Check(Native.Enable(device,0,true));
            callback=samplesAvailable;stopping=false;finished=false;LastError=null;SamplesReceived=0;
            lock(queue){head=tail=available=0;}
            consumer=new Thread(Consume){IsBackground=true,Name="bladeRF SDR# IQ"};
            reader=new Thread(Read){IsBackground=true,Name="bladeRF USB"};
            consumer.Start();reader.Start();Log("START");
        }
    }
    void Read() {
        try {
            while(!stopping) {
                int slot;
                lock(queue) {if(available==Depth)throw new IOException("SDR# processing cannot keep up. Select a lower sample rate.");slot=tail;}
                fixed(short* iq=buffers[slot]) Native.Check(Native.Rx(device,iq,Block,IntPtr.Zero,2000));
                lock(queue){tail=(tail+1)%Depth;++available;SamplesReceived+=Block;Monitor.PulseAll(queue);}
            }
        }catch(Exception e){if(!stopping)Fail(e);}
        finally{lock(queue){finished=true;Monitor.PulseAll(queue);}}
    }
    void Consume() {
        var converted=new Complex[Block];
        try {
            while(true) {
                int slot;
                lock(queue){while(available==0&&!finished&&!stopping)Monitor.Wait(queue);if(stopping||(available==0&&finished))return;slot=head;}
                var iq=buffers[slot];
                fixed(short* src=iq)fixed(Complex* dst=converted) {
                    float* f=(float*)dst;
                    for(int i=0;i<Block*2;i++)f[i]=src[i]*(1f/2048f);
                    lock(queue){head=(head+1)%Depth;--available;}
                    callback!(this,dst,Block);
                }
            }
        }catch(Exception e){if(!stopping)Fail(e);}
    }
    void Fail(Exception e) {
        LastError=e.Message;Log("ERROR "+e);stopping=true;lock(queue)Monitor.PulseAll(queue);
        context?.Post(_=>{if(status!=null)status.Text=LastError;if(control?.IsPlaying==true)control.StopRadio();},null);
    }
    public void Stop() {
        Thread? r,c;
        lock(lifecycle){r=reader;c=consumer;if(r==null)return;stopping=true;}
        lock(queue)Monitor.PulseAll(queue);
        r.Join();c?.Join();
        lock(lifecycle){Native.Enable(device,0,false);reader=consumer=null;callback=null;Log($"STOP samples={SamplesReceived} error={LastError??"none"}");}
    }
    public void Close(){Stop();lock(lifecycle){if(device!=IntPtr.Zero){Native.Close(device);device=IntPtr.Zero;Log("CLOSE");}}}
    public void Dispose(){Close();panel?.Dispose();GC.SuppressFinalize(this);}
    public UserControl Gui=>panel??=CreatePanel();
    UserControl CreatePanel() {
        var result=new UserControl{AutoSize=true,MinimumSize=new Size(280,210)};
        var layout=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true,Padding=new Padding(6)};result.Controls.Add(layout);
        layout.Controls.Add(new Label{Text="bladeRF 2.0 / RX1 / USB 3",AutoSize=true});
        layout.Controls.Add(new Label{Text="Sample rate (stop first)",AutoSize=true});
        var rates=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=250};
        uint[] choices={2000000,4000000,8000000,16000000,30720000,40000000,61400000};
        foreach(uint v in choices)rates.Items.Add($"{v/1e6:0.##} MS/s");rates.SelectedIndex=Array.IndexOf(choices,rate);
        rates.SelectedIndexChanged+=(_,_)=>{
            if(rates.SelectedIndex<0)return;
            if(control?.IsPlaying==true){rates.SelectedIndex=Array.IndexOf(choices,rate);return;}
            Close();rate=choices[rates.SelectedIndex];Utils.SaveSetting("bladerf.rate",rate);
            // Reselecting the source refreshes SDR#'s sample-rate-dependent DSP.
            if(status!=null)status.Text="Rate saved. Reselect bladeRF in Source before starting.";
        };layout.Controls.Add(rates);
        layout.Controls.Add(new Label{Text="Manual gain, dB (hardware limits apply)",AutoSize=true});
        var gainBox=new NumericUpDown{Minimum=-15,Maximum=65,Value=gain,Width=90};
        gainBox.ValueChanged+=(_,_)=>{lock(lifecycle){try{gain=(int)gainBox.Value;if(device!=IntPtr.Zero)ApplyGain();Utils.SaveSetting("bladerf.gain",gain);if(gainBox.Value!=gain)gainBox.Value=gain;}catch(Exception e){if(status!=null)status.Text=e.Message;}}};layout.Controls.Add(gainBox);
        status=new Label{AutoSize=true,MaximumSize=new Size(260,0),Text="RX1. Analog bandwidth up to 56 MHz.\nFull sampled span: 61.4 MHz.\nStream diagnostics: bladerf.log"};layout.Controls.Add(status);return result;
    }
}
