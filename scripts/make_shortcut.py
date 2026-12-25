"""Create (or refresh) the desktop shortcut that opens the desk window: python scripts/make_shortcut.py

WScript.Shell mangles non-ANSI paths (this folder and the shortcut name are Chinese), so the shortcut
is written through the Unicode IShellLinkW interface via a small C# snippet compiled by PowerShell.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHONW = Path(sys.executable).with_name("pythonw.exe")
ICON = ROOT / "assets" / "app.ico"
NAME = "Claude-GPT 协作台.lnk"

CSHARP = r"""
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class Lnk {
  [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class ShellLink {}
  [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
  interface IShellLinkW {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder f, int c, IntPtr d, int fl);
    void GetIDList(out IntPtr p); void SetIDList(IntPtr p);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder s, int c);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder s, int c);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder s, int c);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
    void GetHotkey(out short k); void SetHotkey(short k);
    void GetShowCmd(out int c); void SetShowCmd(int c);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] System.Text.StringBuilder s, int c, out int i);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, int r);
    void Resolve(IntPtr h, int f);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
  }
  public static void Make(string lnk, string target, string args, string dir, string icon, int iconIndex) {
    var l = (IShellLinkW)new ShellLink();
    l.SetPath(target); l.SetArguments(args); l.SetWorkingDirectory(dir); l.SetShowCmd(1);
    l.SetIconLocation(icon, iconIndex); l.SetDescription("Claude and GPT collaboration desk");
    ((IPersistFile)l).Save(lnk, true);
  }
}
"""


def desktop():
    # The real Desktop folder (it may be redirected, e.g. to OneDrive).
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Environment]::GetFolderPath('Desktop')"],
                       capture_output=True, text=True, encoding="utf-8")
    return Path(r.stdout.strip() or Path.home() / "Desktop")


def main():
    lnk = desktop() / NAME
    icon = ICON if ICON.exists() else PYTHONW
    env = {**os.environ, "LNK": str(lnk), "TARGET": str(PYTHONW), "ROOT": str(ROOT), "ICON": str(icon), "CS": CSHARP}
    ps = ("Add-Type -TypeDefinition $env:CS; "
          "[Lnk]::Make($env:LNK, $env:TARGET, '-m collab.app', $env:ROOT, $env:ICON, 0)")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, env=env)
    print(f"快捷方式：{lnk}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
