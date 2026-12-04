using System;
using System.Linq;

namespace AiGodBridge.Game;

internal static class CommandLoader
{
    public static void Load(UpstreamRegistryHook hook, AiGodStartupContext context)
    {
        var log = context.Log;
        var types = UpstreamRegistryHook.GetLoadableTypes(log)
            .OrderBy(type => type.FullName, StringComparer.Ordinal)
            .ToArray();
        foreach (var type in types)
        {
            try
            {
                if (UpstreamRegistryHook.IsStartup(type))
                    UpstreamRegistryHook.CreateStartup(type).Install(context);
            }
            catch (Exception error)
            {
                log.LogError($"Could not install startup {type.FullName}: {error.ToString()}");
            }
        }

        // Upstream has started its HTTP listener, so a request can race startup registration.
        var count = 0;
        foreach (var type in types)
        {
            try
            {
                if (!UpstreamRegistryHook.IsCommand(type))
                    continue;

                var command = UpstreamRegistryHook.CreateCommand(type, log);
                var result = hook.Register(command);
                if (result.Ok)
                    count++;
                else if (result.Duplicate)
                    log.LogWarning(result.Reason);
                else
                    log.LogError($"Could not register {type.FullName}: {result.Reason}");
            }
            catch (Exception error)
            {
                log.LogError($"Could not create command {type.FullName}: {error.ToString()}");
            }
        }

        log.LogInfo($"AiGodBridge {AiGodBridgePlugin.Version}: registered {count} commands into WorldBoxBridge");
    }
}
