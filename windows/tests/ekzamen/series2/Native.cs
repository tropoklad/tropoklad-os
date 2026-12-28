using System;
using System.Runtime.InteropServices;
using System.Text;

namespace ExamSeries2
{
    // Supported Windows APIs only; no direct private display registry writes.
    public static class Native
    {
        [StructLayout(LayoutKind.Sequential)] struct Point { public int X,Y; }
        [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(Point point, uint flags);
        [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
        [DllImport("shcore.dll")] static extern int GetScaleFactorForMonitor(IntPtr monitor, out int scale);
        public static int Scale()
        {
            if (GetSystemMetrics(80) != 1) return 0; // SM_CMONITORS
            int scale;
            Marshal.ThrowExceptionForHR(GetScaleFactorForMonitor(MonitorFromPoint(new Point(),1),out scale));
            return scale;
        }

        [ComImport, Guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IDesktopWallpaper
        {
            void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitor, [MarshalAs(UnmanagedType.LPWStr)] string path);
            [PreserveSig] int GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitor, [MarshalAs(UnmanagedType.LPWStr)] out string path);
            void GetMonitorDevicePathAt(uint index,[MarshalAs(UnmanagedType.LPWStr)] out string monitor);
            void GetMonitorDevicePathCount(out uint count);
            void GetMonitorRECT([MarshalAs(UnmanagedType.LPWStr)] string monitor, out Rect rc);
            void SetBackgroundColor(uint color);
            void GetBackgroundColor(out uint color);
            void SetPosition(int position);
            void GetPosition(out int position);
        }
        [StructLayout(LayoutKind.Sequential)] struct Rect { public int L,T,R,B; }
        [ComImport, Guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD")] class DesktopWallpaper {}
        public sealed class WallpaperState { public string Path; public int Position; public uint Color; }
        public static WallpaperState Wallpaper()
        {
            var api=(IDesktopWallpaper)new DesktopWallpaper();
            try {
                uint count; api.GetMonitorDevicePathCount(out count);
                if(count!=1) throw new NotSupportedException("Single display required.");
                string path; int hr=api.GetWallpaper(null,out path);
                Marshal.ThrowExceptionForHR(hr);
                if(hr!=0||String.IsNullOrEmpty(path)) throw new NotSupportedException("Static image required.");
                int position; uint color; api.GetPosition(out position); api.GetBackgroundColor(out color);
                return new WallpaperState{Path=path,Position=position,Color=color};
            } finally { Marshal.ReleaseComObject(api); }
        }
        public static void RestoreWallpaper(string path,int position,uint color)
        {
            var api=(IDesktopWallpaper)new DesktopWallpaper();
            try { api.SetWallpaper(null,path); api.SetPosition(position); api.SetBackgroundColor(color); }
            finally { Marshal.ReleaseComObject(api); }
        }

        [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator {}
        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMMDeviceEnumerator
        {
            void EnumAudioEndpoints(int flow,uint mask,out IntPtr collection);
            void GetDefaultAudioEndpoint(int dataFlow,int role,out IMMDevice device);
        }
        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMMDevice
        {
            void Activate(ref Guid iid,uint clsctx,IntPtr activationParams,[MarshalAs(UnmanagedType.IUnknown)] out object value);
            void OpenPropertyStore(uint mode,out IntPtr store);
            void GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
            void GetState(out uint state);
        }
        [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioEndpointVolume
        {
            void RegisterControlChangeNotify(IntPtr notify);
            void UnregisterControlChangeNotify(IntPtr notify);
            void GetChannelCount(out uint count);
            void SetMasterVolumeLevel(float db,ref Guid context);
            void SetMasterVolumeLevelScalar(float scalar,ref Guid context);
            void GetMasterVolumeLevel(out float db);
            void GetMasterVolumeLevelScalar(out float scalar);
            void SetChannelVolumeLevel(uint channel,float db,ref Guid context);
            void SetChannelVolumeLevelScalar(uint channel,float scalar,ref Guid context);
            void GetChannelVolumeLevel(uint channel,out float db);
            void GetChannelVolumeLevelScalar(uint channel,out float scalar);
            void SetMute([MarshalAs(UnmanagedType.Bool)] bool mute,ref Guid context);
            void GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
            void GetVolumeStepInfo(out uint step,out uint steps);
        }
        public sealed class AudioState { public string Id; public float Scalar; public bool Mute; public uint Steps; }
        static AudioState AudioCore(string expectedId,float scalar,bool mute,bool restore)
        {
            var enumerator=(IMMDeviceEnumerator)new MMDeviceEnumerator();
            IMMDevice device=null; IAudioEndpointVolume volume=null;
            try {
                enumerator.GetDefaultAudioEndpoint(0,1,out device); // default rendering multimedia endpoint
                string id; device.GetId(out id); uint state; device.GetState(out state);
                if(state!=1) throw new NotSupportedException("No active output endpoint.");
                var iid=typeof(IAudioEndpointVolume).GUID; object obj;
                device.Activate(ref iid,23,IntPtr.Zero,out obj);
                volume=(IAudioEndpointVolume)obj;
                if(restore) {
                    if(!String.Equals(id,expectedId,StringComparison.Ordinal)) throw new InvalidOperationException("Output endpoint changed.");
                    var context=Guid.Empty;
                    volume.SetMasterVolumeLevelScalar(scalar,ref context);
                    volume.SetMute(mute,ref context);
                }
                float now; bool muted; uint step,steps;
                volume.GetMasterVolumeLevelScalar(out now); volume.GetMute(out muted); volume.GetVolumeStepInfo(out step,out steps);
                return new AudioState{Id=id,Scalar=now,Mute=muted,Steps=steps};
            } finally {
                if(volume!=null) Marshal.ReleaseComObject(volume);
                if(device!=null) Marshal.ReleaseComObject(device);
                Marshal.ReleaseComObject(enumerator);
            }
        }
        public static AudioState Audio() { return AudioCore(null,0,false,false); }
        public static void RestoreAudio(string id,float scalar,bool mute) { AudioCore(id,scalar,mute,true); }

        [DllImport("powrprof.dll")] static extern uint PowerGetActiveScheme(IntPtr key,out IntPtr scheme);
        [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr mem);
        [DllImport("powrprof.dll")] static extern uint PowerReadACValueIndex(IntPtr key,ref Guid scheme,ref Guid sub,ref Guid setting,out uint value);
        [DllImport("powrprof.dll")] static extern uint PowerReadDCValueIndex(IntPtr key,ref Guid scheme,ref Guid sub,ref Guid setting,out uint value);
        [DllImport("powrprof.dll")] static extern uint PowerWriteACValueIndex(IntPtr key,ref Guid scheme,ref Guid sub,ref Guid setting,uint value);
        [DllImport("powrprof.dll")] static extern uint PowerSetActiveScheme(IntPtr key,ref Guid scheme);
        static Guid Video=new Guid("7516B95F-F776-4464-8C53-06167F40CC99");
        static Guid VideoIdle=new Guid("3C0BC021-C8A8-4E07-A973-6B14CBCB2B7E");
        static Guid Sleep=new Guid("238C9FA8-0AAD-41ED-83F4-97BE242C8F20");
        static Guid SleepIdle=new Guid("29F6C1DB-86DA-48C5-9FDB-F2B67B1F44DA");
        static void Ok(uint error) { if(error!=0) throw new System.ComponentModel.Win32Exception((int)error); }
        static Guid Active()
        {
            IntPtr mem; Ok(PowerGetActiveScheme(IntPtr.Zero,out mem));
            try { return (Guid)Marshal.PtrToStructure(mem,typeof(Guid)); }
            finally { LocalFree(mem); }
        }
        public sealed class PowerState { public string Scheme; public uint DisplayAC,DisplayDC,SleepAC,SleepDC; }
        public static PowerState Power()
        {
            Guid scheme=Active(); uint a,b,c,d;
            Ok(PowerReadACValueIndex(IntPtr.Zero,ref scheme,ref Video,ref VideoIdle,out a));
            Ok(PowerReadDCValueIndex(IntPtr.Zero,ref scheme,ref Video,ref VideoIdle,out b));
            Ok(PowerReadACValueIndex(IntPtr.Zero,ref scheme,ref Sleep,ref SleepIdle,out c));
            Ok(PowerReadDCValueIndex(IntPtr.Zero,ref scheme,ref Sleep,ref SleepIdle,out d));
            return new PowerState{Scheme=scheme.ToString("D"),DisplayAC=a,DisplayDC=b,SleepAC=c,SleepDC=d};
        }
        public static void RestoreDisplayTimeout(string scheme,uint seconds)
        {
            Guid id=new Guid(scheme);
            if(Active()!=id) throw new InvalidOperationException("Power plan changed; use checkpoint.");
            Ok(PowerWriteACValueIndex(IntPtr.Zero,ref id,ref Video,ref VideoIdle,seconds));
            Ok(PowerSetActiveScheme(IntPtr.Zero,ref id));
        }
    }
}
