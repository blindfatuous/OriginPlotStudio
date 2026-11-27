using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

internal static class UpdateHandoff
{
    private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private const string AppName = "OriginPlotStudio.exe";
    private const string MarkerName = "installed.json";
    private const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\OriginPlotStudio_is1";
    private const int AppReadyTimeoutSeconds = 75;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateJobObject(IntPtr attributes, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateJobObject(IntPtr job, uint exitCode);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    private static int Main(string[] args)
    {
        // This helper runs out of the update cache, after the extracted app has been closed.
        if (args.Length != 6)
            return 2;

        var receipt = Path.GetFullPath(args[5]);
        try
        {
            var parentPid = Int32.Parse(args[0]);
            var app = Path.GetFullPath(args[1]);
            var installer = Path.GetFullPath(args[2]);
            var hash = args[3];
            var version = args[4];
            if (parentPid < 1 || !String.Equals(Path.GetFileName(app), AppName, StringComparison.OrdinalIgnoreCase)
                || !Regex.IsMatch(hash, @"\A[0-9a-fA-F]{64}\z")
                || !Regex.IsMatch(version, @"\A[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9][A-Za-z0-9.-]*)?\z")
                || String.Equals(app, installer, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("更新助手收到的参数无效。");

            var installDirectory = Path.GetDirectoryName(app);
            var cacheDirectory = Path.GetDirectoryName(receipt);
            if (!String.Equals(Path.GetFileName(receipt), "install-result.json", StringComparison.OrdinalIgnoreCase)
                || String.Equals(cacheDirectory, installDirectory, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("更新结果文件路径无效。");

            var key = Hash(Utf8.GetBytes(installDirectory.ToUpperInvariant()));
            using (var mutex = new Mutex(false, @"Local\OriginPlotStudioUpdate-" + key))
            {
                try
                {
                    if (!mutex.WaitOne(0))
                        return 3;
                }
                catch (AbandonedMutexException)
                {
                    // Windows has granted us ownership after the previous helper stopped.
                }

                try
                {
                    return Install(parentPid, app, installer, hash, version, receipt);
                }
                finally
                {
                    mutex.ReleaseMutex();
                }
            }
        }
        catch (Exception ex)
        {
            WriteReceipt(receipt, false, "", ex.Message, false);
            return 1;
        }
    }

    private static int Install(int parentPid, string app, string installer, string expectedHash,
        string newVersion, string receipt)
    {
        var directory = Path.GetDirectoryName(app);
        var cache = Path.GetDirectoryName(receipt);
        var marker = Path.Combine(directory, MarkerName);
        var previousVersion = ReadVersion(marker);
        var scratch = Guid.NewGuid().ToString("N");
        var ready = Path.Combine(cache, "update-ready-" + scratch + ".json");
        var backup = Path.Combine(cache, "rollback-" + scratch);
        var appBackup = Path.Combine(backup, AppName);
        var markerBackup = Path.Combine(backup, MarkerName);
        var parentExited = false;
        var installStarted = false;
        var restored = false;
        var newAppReady = false;

        try
        {
            WaitForPreviousProcess(parentPid, app);
            parentExited = true;
            Directory.CreateDirectory(backup);
            File.Copy(app, appBackup);
            File.Copy(marker, markerBackup);

            // Keep a read handle open through setup so the verified file cannot be replaced while it runs.
            using (var download = new FileStream(installer, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                if (!String.Equals(Hash(download), expectedHash, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("安装包完整性校验失败。请重新下载后再更新。");

                var setup = Child(installer, Path.GetDirectoryName(installer));
                setup.Arguments = "/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCLOSEAPPLICATIONS "
                    + "/NORESTARTAPPLICATIONS /RESTARTEXITCODE=3010 /DIR=" + Quote(directory)
                    + " /LOG=" + Quote(Path.Combine(cache, "installer.log"));
                setup.EnvironmentVariables["TEMP"] = backup;
                setup.EnvironmentVariables["TMP"] = backup;
                installStarted = true;
                using (var process = Start(setup))
                {
                    if (!process.Process.WaitForExit(600000))
                    {
                        process.Stop();
                        throw new InvalidOperationException("更新安装超过 10 分钟，已结束安装。");
                    }
                    if (process.Process.ExitCode != 0)
                        throw new InvalidOperationException("更新安装未完成。安装器退出码 " + process.Process.ExitCode + "。");
                }
            }

            if (!File.Exists(app) || !String.Equals(ReadVersion(marker), newVersion, StringComparison.Ordinal))
                throw new InvalidOperationException("安装后的程序版本与更新包不一致。");

            var launcher = Child(app, directory);
            launcher.Arguments = "--update-ready " + Quote(ready);
            using (var next = Start(launcher))
            {
                var clock = Stopwatch.StartNew();
                while (clock.Elapsed.TotalSeconds < AppReadyTimeoutSeconds && !File.Exists(ready))
                {
                    if (next.Process.WaitForExit(250))
                        break;
                }
                if (!File.Exists(ready))
                {
                    next.Stop();
                    throw new InvalidOperationException("更新后的工作台未能完成启动。");
                }
            }

            newAppReady = true;
            WriteReceipt(receipt, true, newVersion, "", false);
            return 0;
        }
        catch (Exception ex)
        {
            if (newAppReady)
                throw;
            var reason = ex.Message;
            if (installStarted)
            {
                try
                {
                    Restore(appBackup, app);
                    Restore(markerBackup, marker);
                    RestoreDisplayVersion(directory, previousVersion, newVersion);
                    restored = true;
                }
                catch (Exception restoreError)
                {
                    reason += " 恢复旧版失败。备份位于 " + backup + "。 " + restoreError.Message;
                }
            }
            WriteReceipt(receipt, false, restored || !installStarted ? previousVersion : "", reason, restored);
            if (parentExited && (!installStarted || restored) && File.Exists(app))
            {
                using (var previous = Process.Start(Child(app, directory))) { }
            }
            return 1;
        }
        finally
        {
            TryDelete(ready);
            if (!installStarted || restored || newAppReady)
            {
                TryDelete(appBackup);
                TryDelete(markerBackup);
                try { Directory.Delete(backup); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    private static void WaitForPreviousProcess(int pid, string app)
    {
        Process process;
        try { process = Process.GetProcessById(pid); }
        catch (ArgumentException) { return; }
        using (process)
        {
            if (process.HasExited)
                return;
            if (!String.Equals(process.MainModule.FileName, app, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("无法确认原工作台进程。请关闭后重新尝试更新。");
            if (!process.WaitForExit(60000))
                throw new InvalidOperationException("工作台仍在运行，更新未开始。请关闭工作台后重试。");
        }
    }

    private static ProcessStartInfo Child(string path, string directory)
    {
        var info = new ProcessStartInfo(path) {
            WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true
        };
        var inherited = new List<string>();
        foreach (DictionaryEntry entry in info.EnvironmentVariables)
        {
            var name = (string) entry.Key;
            if (name.StartsWith("_PYI_", StringComparison.OrdinalIgnoreCase))
                inherited.Add(name);
        }
        foreach (var name in inherited)
            info.EnvironmentVariables.Remove(name);
        info.EnvironmentVariables["PYINSTALLER_RESET_ENVIRONMENT"] = "1";
        return info;
    }

    private static OwnedProcess Start(ProcessStartInfo info)
    {
        var process = Process.Start(info);
        if (process == null)
            throw new InvalidOperationException("无法启动 " + Path.GetFileName(info.FileName) + "。");
        return new OwnedProcess(process);
    }

    private sealed class OwnedProcess : IDisposable
    {
        internal readonly Process Process;
        private readonly IntPtr job;

        internal OwnedProcess(Process process)
        {
            Process = process;
            job = CreateJobObject(IntPtr.Zero, null);
            if (job != IntPtr.Zero && !AssignProcessToJobObject(job, process.Handle))
            {
                CloseHandle(job);
                job = IntPtr.Zero;
            }
        }

        internal void Stop()
        {
            if (job != IntPtr.Zero)
            {
                TerminateJobObject(job, 1);
            }
            else if (!Process.HasExited)
            {
                var taskkill = Child(Path.Combine(Environment.SystemDirectory, "taskkill.exe"), Environment.SystemDirectory);
                taskkill.Arguments = "/PID " + Process.Id + " /T /F";
                using (var kill = Process.Start(taskkill))
                {
                    if (kill != null) kill.WaitForExit(8000);
                }
            }
            Process.WaitForExit(10000);
        }

        public void Dispose()
        {
            if (job != IntPtr.Zero)
                CloseHandle(job);
            Process.Dispose();
        }
    }

    private static void Restore(string source, string destination)
    {
        var replacement = destination + ".restore-" + Guid.NewGuid().ToString("N");
        try
        {
            File.Copy(source, replacement);
            for (var retry = 0; ; retry++)
                try
                {
                    if (File.Exists(destination)) File.Replace(replacement, destination, null);
                    else File.Move(replacement, destination);
                    return;
                }
                catch (IOException)
                {
                    if (retry == 19) throw;
                    Thread.Sleep(250);
                }
        }
        finally
        {
            TryDelete(replacement);
        }
    }

    private static void RestoreDisplayVersion(string path, string oldVersion, string newVersion)
    {
        using (var key = Registry.CurrentUser.OpenSubKey(UninstallKey, true))
        {
            if (key == null) return;
            var location = Convert.ToString(key.GetValue("InstallLocation")).TrimEnd('\\');
            if (String.Equals(location, path, StringComparison.OrdinalIgnoreCase)
                && String.Equals(Convert.ToString(key.GetValue("DisplayVersion")), newVersion, StringComparison.Ordinal))
                key.SetValue("DisplayVersion", oldVersion);
        }
    }

    private static void WriteReceipt(string path, bool ok, string version, string error, bool rolledBack)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temporary, Json.Serialize(new {
                ok = ok, version = version, error = error, rolled_back = rolledBack
            }), Utf8);
            if (File.Exists(path)) File.Replace(temporary, path, null);
            else File.Move(temporary, path);
        }
        finally
        {
            TryDelete(temporary);
        }
    }

    private static string ReadVersion(string marker)
    {
        var identity = Json.Deserialize<Dictionary<string, string>>(File.ReadAllText(marker, Utf8));
        string version;
        if (identity == null || !identity.TryGetValue("version", out version) || String.IsNullOrWhiteSpace(version))
            throw new InvalidOperationException("安装目录中缺少有效的版本信息。");
        return version;
    }

    private static string Hash(Stream stream)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    private static string Hash(byte[] bytes)
    {
        using (var stream = new MemoryStream(bytes))
            return Hash(stream);
    }

    private static string Quote(string value)
    {
        if (value.Contains("\"")) throw new ArgumentException("文件名包含不可用的引号。");
        var suffixLength = value.Length - value.TrimEnd('\\').Length;
        return "\"" + value + new string('\\', suffixLength) + "\"";
    }

    private static void TryDelete(string path)
    {
        try { File.Delete(path); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}
