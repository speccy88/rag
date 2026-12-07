using System;
using System.Collections.Generic;
using System.IO;
using System.Management.Automation;
using System.Management.Automation.Runspaces;
using System.Threading;

namespace TechnicalKnowledgeBase
{
    internal static class DesktopHost
    {
        [STAThread]
        private static int Main(string[] args)
        {
            var directory = AppDomain.CurrentDomain.BaseDirectory;
            try
            {
                using (var runspace = RunspaceFactory.CreateRunspace())
                {
                    runspace.ApartmentState = ApartmentState.STA;
                    runspace.ThreadOptions = PSThreadOptions.UseCurrentThread;
                    runspace.Open();
                    using (var powershell = PowerShell.Create())
                    {
                        powershell.Runspace = runspace;
                        var source = Path.Combine(directory, "TechnicalKnowledgeBase.ps1");
                        powershell.AddScript(File.ReadAllText(source), useLocalScope: true);
                        powershell.AddParameter("DesktopRoot", directory);
                        foreach (var parameter in Arguments(args))
                            powershell.AddParameter(parameter.Key, parameter.Value);
                        powershell.Invoke();
                        if (powershell.HadErrors)
                            throw new InvalidOperationException(string.Join(Environment.NewLine, powershell.Streams.Error));
                    }
                }
                return 0;
            }
            catch (Exception error)
            {
                var data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "TechnicalKnowledgeBase");
                Directory.CreateDirectory(data);
                File.AppendAllText(Path.Combine(data, "desktop-errors.log"), DateTimeOffset.Now + " " + error + Environment.NewLine);
                System.Windows.Forms.MessageBox.Show(error.GetBaseException().Message, "Technical Knowledge Base");
                return 1;
            }
        }

        private static IEnumerable<KeyValuePair<string, string>> Arguments(string[] args)
        {
            for (var index = 0; index < args.Length; index += 2)
            {
                if (index + 1 == args.Length || !args[index].StartsWith("-", StringComparison.Ordinal))
                    throw new ArgumentException("Launch arguments must be named, with one value each.");
                yield return new KeyValuePair<string, string>(args[index].TrimStart('-'), args[index + 1]);
            }
        }
    }
}
