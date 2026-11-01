using SDRSharp.BladeRF;
using SDRSharp.Radio;
unsafe class Program {
 static long count;static double power;
 static void Receive(object sender,Complex* iq,int length){Interlocked.Add(ref count,length);for(int i=0;i<length;i+=256){float* v=(float*)(iq+i);power+=v[0]*v[0]+v[1]*v[1];}}
 static void Main(){foreach(var f in typeof(Complex).GetFields())Console.WriteLine($"FIELD {f.Name} offset={System.Runtime.InteropServices.Marshal.OffsetOf<Complex>(f.Name)}");Utils.OpenConfig("smoke.config"); using var source=new BladeRFIO();source.Frequency=430700000;source.Open();Console.WriteLine($"OPEN rate={source.Samplerate}");source.Start(Receive);Thread.Sleep(5000);source.Stop();Console.WriteLine($"samples={count} power={power} error={source.LastError}");if(count<200000000||power<=0||source.LastError!=null)Environment.Exit(1);source.Start(Receive);Thread.Sleep(1000);source.Stop();Console.WriteLine($"RESTART samples={source.SamplesReceived} error={source.LastError}");if(source.SamplesReceived<10000000||source.LastError!=null)Environment.Exit(2);}
}



