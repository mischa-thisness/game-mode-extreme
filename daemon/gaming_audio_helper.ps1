param(
    [Parameter(Mandatory=$true)][ValidateSet("inspect","set","restore")][string]$Action,
    [string]$OutMatch = "Headphones (Realtek(R) Audio)",
    [string]$InMatch = "Microphone (Realtek(R) Audio)",
    [string]$OutId = "",
    [string]$InId = "",
    [string]$R0 = "",
    [string]$R1 = "",
    [string]$R2 = "",
    [string]$C0 = "",
    [string]$C1 = "",
    [string]$C2 = "",
    # Admin-only directory (passed by the daemon) where the compiled CoreAudio wrapper is cached.
    [string]$CacheDir = ""
)

$ErrorActionPreference = 'Stop'

$GamingAudioCtlSource = @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class GamingAudioCtl
{
    private const uint DEVICE_STATE_ACTIVE = 0x00000001;
    private const uint STGM_READ = 0x00000000;
    private static readonly Guid CLSID_MMDeviceEnumerator = new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E");
    private static readonly Guid CLSID_PolicyConfigClient = new Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9");
    private static readonly PropertyKey PKEY_Device_FriendlyName = new PropertyKey(new Guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14);
    // EndpointFormFactor (3 = Headphones, 4 = Microphone, 5 = Headset); unlike the friendly name it is not localized.
    private static readonly PropertyKey PKEY_AudioEndpoint_FormFactor = new PropertyKey(new Guid("1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E"), 0);

    public sealed class EndpointInfo
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public int FormFactor { get; set; }
    }

    public sealed class AudioSnapshot
    {
        public string RenderRole0Id { get; set; }
        public string RenderRole0Name { get; set; }
        public string RenderRole1Id { get; set; }
        public string RenderRole1Name { get; set; }
        public string RenderRole2Id { get; set; }
        public string RenderRole2Name { get; set; }
        public string CaptureRole0Id { get; set; }
        public string CaptureRole0Name { get; set; }
        public string CaptureRole1Id { get; set; }
        public string CaptureRole1Name { get; set; }
        public string CaptureRole2Id { get; set; }
        public string CaptureRole2Name { get; set; }
        public List<EndpointInfo> ActiveRender { get; set; }
        public List<EndpointInfo> ActiveCapture { get; set; }
    }

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(ref PropVariant pvar);

    [StructLayout(LayoutKind.Sequential)]
    private struct PropertyKey
    {
        public Guid fmtid;
        public uint pid;
        public PropertyKey(Guid g, uint p) { fmtid = g; pid = p; }
    }

    // Native PROPVARIANT is 24 bytes on x64 (16 on x86): GetValue copies and PropVariantClear zeroes all of it.
    [StructLayout(LayoutKind.Explicit, Size = 24)]
    private struct PropVariant
    {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr p;
        [FieldOffset(8)] public uint ulVal;
    }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IMMDeviceCollection ppDevices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection
    {
        [PreserveSig] int GetCount(out uint pcDevices);
        [PreserveSig] int Item(uint nDevice, out IMMDevice ppDevice);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice
    {
        [PreserveSig] int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        [PreserveSig] int OpenPropertyStore(uint stgmAccess, out IPropertyStore ppProperties);
        [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId);
        [PreserveSig] int GetState(out uint pdwState);
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        [PreserveSig] int GetCount(out uint cProps);
        [PreserveSig] int GetAt(uint iProp, out PropertyKey pkey);
        [PreserveSig] int GetValue(ref PropertyKey key, out PropVariant pv);
    }

    [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPolicyConfig
    {
        [PreserveSig] int GetMixFormat(string pszDeviceName, IntPtr ppFormat);
        [PreserveSig] int GetDeviceFormat(string pszDeviceName, int bDefault, IntPtr ppFormat);
        [PreserveSig] int ResetDeviceFormat(string pszDeviceName);
        [PreserveSig] int SetDeviceFormat(string pszDeviceName, IntPtr pEndpointFormat, IntPtr mixFormat);
        [PreserveSig] int GetProcessingPeriod(string pszDeviceName, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
        [PreserveSig] int SetProcessingPeriod(string pszDeviceName, IntPtr pmftPeriod);
        [PreserveSig] int GetShareMode(string pszDeviceName, IntPtr pMode);
        [PreserveSig] int SetShareMode(string pszDeviceName, IntPtr mode);
        [PreserveSig] int GetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        [PreserveSig] int SetPropertyValue(string pszDeviceName, int bFxStore, IntPtr key, IntPtr pv);
        [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int role);
        [PreserveSig] int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int bVisible);
    }

    private static string GetName(IMMDevice dev)
    {
        try
        {
            IPropertyStore store;
            if (dev.OpenPropertyStore(STGM_READ, out store) != 0 || store == null) return "";
            try
            {
                PropertyKey k = PKEY_Device_FriendlyName;
                PropVariant pv;
                if (store.GetValue(ref k, out pv) == 0)
                {
                    try
                    {
                        if (pv.vt == 31 && pv.p != IntPtr.Zero) return Marshal.PtrToStringUni(pv.p) ?? "";
                    }
                    finally { PropVariantClear(ref pv); }
                }
            }
            finally { Marshal.ReleaseComObject(store); }
        }
        catch { }
        return "";
    }

    private static int GetFormFactor(IMMDevice dev)
    {
        try
        {
            IPropertyStore store;
            if (dev.OpenPropertyStore(STGM_READ, out store) != 0 || store == null) return -1;
            try
            {
                PropertyKey k = PKEY_AudioEndpoint_FormFactor;
                PropVariant pv;
                if (store.GetValue(ref k, out pv) == 0)
                {
                    try
                    {
                        if (pv.vt == 19) return (int)pv.ulVal;  // VT_UI4
                    }
                    finally { PropVariantClear(ref pv); }
                }
            }
            finally { Marshal.ReleaseComObject(store); }
        }
        catch { }
        return -1;
    }

    private static EndpointInfo GetDefault(IMMDeviceEnumerator en, int flow, int role)
    {
        try
        {
            IMMDevice dev;
            if (en.GetDefaultAudioEndpoint(flow, role, out dev) == 0 && dev != null)
            {
                try
                {
                    string id;
                    dev.GetId(out id);
                    return new EndpointInfo { Id = id ?? "", Name = GetName(dev), FormFactor = GetFormFactor(dev) };
                }
                finally { Marshal.ReleaseComObject(dev); }
            }
        }
        catch { }
        return new EndpointInfo { Id = "", Name = "", FormFactor = -1 };
    }

    private static List<EndpointInfo> ListActive(IMMDeviceEnumerator en, int flow)
    {
        var list = new List<EndpointInfo>();
        try
        {
            IMMDeviceCollection col;
            if (en.EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, out col) == 0 && col != null)
            {
                try
                {
                    uint cnt;
                    col.GetCount(out cnt);
                    for (uint i = 0; i < cnt; i++)
                    {
                        IMMDevice dev;
                        if (col.Item(i, out dev) == 0 && dev != null)
                        {
                            try
                            {
                                string id;
                                dev.GetId(out id);
                                list.Add(new EndpointInfo { Id = id ?? "", Name = GetName(dev), FormFactor = GetFormFactor(dev) });
                            }
                            finally { Marshal.ReleaseComObject(dev); }
                        }
                    }
                }
                finally { Marshal.ReleaseComObject(col); }
            }
        }
        catch { }
        return list;
    }

    public static AudioSnapshot Inspect()
    {
        var en = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator));
        try
        {
            var r0 = GetDefault(en, 0, 0);
            var r1 = GetDefault(en, 0, 1);
            var r2 = GetDefault(en, 0, 2);
            var c0 = GetDefault(en, 1, 0);
            var c1 = GetDefault(en, 1, 1);
            var c2 = GetDefault(en, 1, 2);
            return new AudioSnapshot
            {
                RenderRole0Id = r0.Id, RenderRole0Name = r0.Name,
                RenderRole1Id = r1.Id, RenderRole1Name = r1.Name,
                RenderRole2Id = r2.Id, RenderRole2Name = r2.Name,
                CaptureRole0Id = c0.Id, CaptureRole0Name = c0.Name,
                CaptureRole1Id = c1.Id, CaptureRole1Name = c1.Name,
                CaptureRole2Id = c2.Id, CaptureRole2Name = c2.Name,
                ActiveRender = ListActive(en, 0),
                ActiveCapture = ListActive(en, 1)
            };
        }
        finally { Marshal.ReleaseComObject(en); }
    }

    public static bool SetDefaultForRole(string deviceId, int role)
    {
        if (string.IsNullOrWhiteSpace(deviceId)) return false;
        var pol = (IPolicyConfig)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_PolicyConfigClient));
        try
        {
            return pol.SetDefaultEndpoint(deviceId, role) == 0;
        }
        finally { Marshal.ReleaseComObject(pol); }
    }

    public static bool SetDefaultAllRoles(string deviceId)
    {
        if (string.IsNullOrWhiteSpace(deviceId)) return false;
        var pol = (IPolicyConfig)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_PolicyConfigClient));
        try
        {
            int a = pol.SetDefaultEndpoint(deviceId, 0);
            int b = pol.SetDefaultEndpoint(deviceId, 1);
            int c = pol.SetDefaultEndpoint(deviceId, 2);
            return (a == 0) && (b == 0) && (c == 0);
        }
        finally { Marshal.ReleaseComObject(pol); }
    }
}
"@

function Import-GamingAudioCtl([string]$src, [string]$cacheDir) {
    # Compiling the wrapper runs the C# compiler (with temp files) in every new process. With a cache
    # directory the DLL is compiled once, named by a hash of the source so an edited wrapper is rebuilt,
    # and loaded from there afterwards. Any cache problem falls back to the in-memory compile.
    if ($cacheDir -and (Test-Path -LiteralPath $cacheDir -PathType Container)) {
        $dll = $null
        try {
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try { $digest = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($src)) } finally { $sha.Dispose() }
            $hash = -join ($digest | ForEach-Object { $_.ToString("x2") })
            $dll = Join-Path $cacheDir ("GamingAudioCtl-" + $hash.Substring(0, 16) + ".dll")
            if (-not (Test-Path -LiteralPath $dll -PathType Leaf)) {
                $tmp = Join-Path $cacheDir ("GamingAudioCtl." + $PID + ".tmp.dll")
                Add-Type -TypeDefinition $src -OutputAssembly $tmp -OutputType Library
                try {
                    Move-Item -LiteralPath $tmp -Destination $dll -ErrorAction Stop
                } catch {
                    # Another helper finished first; use its copy.
                    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
                }
                Get-ChildItem -LiteralPath $cacheDir -Filter "GamingAudioCtl-*.dll" -ErrorAction SilentlyContinue |
                    Where-Object { $_.FullName -ne $dll } |
                    Remove-Item -Force -ErrorAction SilentlyContinue
            }
            Add-Type -Path $dll
            return
        } catch {
            if ($dll -and -not ("GamingAudioCtl" -as [type])) {
                Remove-Item -LiteralPath $dll -Force -ErrorAction SilentlyContinue
            }
        }
    }
    if (-not ("GamingAudioCtl" -as [type])) {
        Add-Type -TypeDefinition $src
    }
}

Import-GamingAudioCtl $GamingAudioCtlSource $CacheDir

function Find-TargetOutput($list, [string]$matchStr) {
    if (-not $list) { return $null }
    if ($matchStr) {
        $exact = $list | Where-Object { $_.Name -ieq $matchStr } | Select-Object -First 1
        if ($exact) { return $exact }
        $sub = $list | Where-Object { $_.Name -like "*$matchStr*" } | Select-Object -First 1
        if ($sub) { return $sub }
    }
    # Fallbacks: the endpoint form factor first (3 = Headphones; not localized, unlike the device name),
    # then the English name for drivers that report no form factor. "Realtek" is a brand, not localized.
    $ff = $list | Where-Object { $_.FormFactor -eq 3 -and $_.Name -match 'realtek' } | Select-Object -First 1
    if ($ff) { return $ff }
    $ff = $list | Where-Object { $_.FormFactor -eq 3 } | Select-Object -First 1
    if ($ff) { return $ff }
    $rtk = $list | Where-Object { $_.Name -match 'headphone' -and $_.Name -match 'realtek' } | Select-Object -First 1
    if ($rtk) { return $rtk }
    return ($list | Where-Object { $_.Name -match 'headphone' } | Select-Object -First 1)
}

function Find-TargetInput($list, [string]$matchStr) {
    if (-not $list) { return $null }
    if ($matchStr) {
        $exact = $list | Where-Object { $_.Name -ieq $matchStr } | Select-Object -First 1
        if ($exact) { return $exact }
        $sub = $list | Where-Object { $_.Name -like "*$matchStr*" -and $_.Name -notmatch 'array' } | Select-Object -First 1
        if ($sub) { return $sub }
    }
    # Form factor 4 = Microphone (not localized) before the English device name.
    $ff = $list | Where-Object { $_.FormFactor -eq 4 -and $_.Name -match 'realtek' -and $_.Name -notmatch 'array' } | Select-Object -First 1
    if ($ff) { return $ff }
    return ($list | Where-Object { $_.Name -match 'microphone' -and $_.Name -match 'realtek' -and $_.Name -notmatch 'array' } | Select-Object -First 1)
}

if ($Action -eq "inspect") {
    $snap = [GamingAudioCtl]::Inspect()
    $tOut = Find-TargetOutput $snap.ActiveRender $OutMatch
    $tIn  = Find-TargetInput $snap.ActiveCapture $InMatch
    @{
        ok = $true
        default_render = @{
            role0 = @{ id = $snap.RenderRole0Id; name = $snap.RenderRole0Name }
            role1 = @{ id = $snap.RenderRole1Id; name = $snap.RenderRole1Name }
            role2 = @{ id = $snap.RenderRole2Id; name = $snap.RenderRole2Name }
        }
        default_capture = @{
            role0 = @{ id = $snap.CaptureRole0Id; name = $snap.CaptureRole0Name }
            role1 = @{ id = $snap.CaptureRole1Id; name = $snap.CaptureRole1Name }
            role2 = @{ id = $snap.CaptureRole2Id; name = $snap.CaptureRole2Name }
        }
        target_output = if ($tOut) { @{ id = $tOut.Id; name = $tOut.Name } } else { $null }
        target_input  = if ($tIn)  { @{ id = $tIn.Id;  name = $tIn.Name } }  else { $null }
        active_render = @($snap.ActiveRender | ForEach-Object { @{ id = $_.Id; name = $_.Name; form_factor = $_.FormFactor } })
        active_capture = @($snap.ActiveCapture | ForEach-Object { @{ id = $_.Id; name = $_.Name; form_factor = $_.FormFactor } })
    } | ConvertTo-Json -Depth 5 -Compress
    exit 0
}

if ($Action -eq "set") {
    $outOk = $false
    $inOk = $false
    if ($OutId) { $outOk = [GamingAudioCtl]::SetDefaultAllRoles($OutId) }
    if ($InId)  { $inOk  = [GamingAudioCtl]::SetDefaultAllRoles($InId) }
    @{ ok = $true; out_ok = $outOk; in_ok = $inOk } | ConvertTo-Json -Compress
    exit 0
}

if ($Action -eq "restore") {
    $rOk = @()
    if ($R0) { $rOk += [GamingAudioCtl]::SetDefaultForRole($R0, 0) }
    if ($R1) { $rOk += [GamingAudioCtl]::SetDefaultForRole($R1, 1) }
    if ($R2) { $rOk += [GamingAudioCtl]::SetDefaultForRole($R2, 2) }
    $cOk = @()
    if ($C0) { $cOk += [GamingAudioCtl]::SetDefaultForRole($C0, 0) }
    if ($C1) { $cOk += [GamingAudioCtl]::SetDefaultForRole($C1, 1) }
    if ($C2) { $cOk += [GamingAudioCtl]::SetDefaultForRole($C2, 2) }
    @{ ok = $true; render_restored = ($rOk -notcontains $false); capture_restored = ($cOk -notcontains $false) } | ConvertTo-Json -Compress
    exit 0
}
