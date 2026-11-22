using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Threading;

[assembly: AssemblyTitle("Animacy")]
[assembly: AssemblyDescription("Starts Animacy for the Skyrim game client")]

internal static class AnimacyLauncher
{
    public static int Main()
    {
        string logPath = null;
        try
        {
            string directory = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            var config = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (string line in File.ReadAllLines(Path.Combine(directory, "animacy-launch.ini")))
            {
                int separator = line.IndexOf('=');
                if (separator > 0)
                    config[line.Substring(0, separator)] = line.Substring(separator + 1);
            }
            string data = config["data"];
            Directory.CreateDirectory(data);
            logPath = Path.Combine(data, "mo2-launcher.log");
            int port = int.Parse(config["port"], System.Globalization.CultureInfo.InvariantCulture);
            using (var mutex = new Mutex(false, "Local\\Animacy-Skyrim-" + port))
            {
                try
                {
                    if (!mutex.WaitOne(0))
                        return 0;
                }
                catch (AbandonedMutexException) { }
                try
                {
                    if (IsAnimacy(port))
                        return 0;
                    if (IsListening(port))
                        throw new InvalidOperationException("Another server is listening on port " + port + ".");

                    var start = new ProcessStartInfo
                    {
                        FileName = config["python"],
                        Arguments = "-m animacy serve --host 127.0.0.1 --port " + port,
                        WorkingDirectory = config["source"],
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };
                    start.EnvironmentVariables["ANIMACY_DATA_DIR"] = data;
                    using (Process process = Process.Start(start))
                    {
                        var clock = Stopwatch.StartNew();
                        while (clock.Elapsed.TotalSeconds < 12 && !process.HasExited)
                        {
                            if (IsAnimacy(port))
                                return 0;
                            Thread.Sleep(150);
                        }
                        throw new InvalidOperationException("Animacy did not answer on port " + port + ".");
                    }
                }
                finally
                {
                    mutex.ReleaseMutex();
                }
            }
        }
        catch (Exception error)
        {
            if (logPath != null)
                File.AppendAllText(logPath, DateTimeOffset.Now.ToString("o") + " " + error.Message + Environment.NewLine);
            return 1;
        }
    }

    private static bool IsListening(int port)
    {
        using (var client = new TcpClient())
        {
            try
            {
                client.Connect(IPAddress.Loopback, port);
                return true;
            }
            catch (SocketException) { return false; }
        }
    }

    private static bool IsAnimacy(int port)
    {
        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/health");
        request.Proxy = null;
        request.Timeout = 600;
        request.AllowAutoRedirect = false;
        try
        {
            using (var response = (HttpWebResponse)request.GetResponse())
                return response.StatusCode == HttpStatusCode.OK && response.Headers["X-Animacy-Version"] != null;
        }
        catch (WebException error)
        {
            if (error.Response != null)
                error.Response.Dispose();
            return false;
        }
    }
}
