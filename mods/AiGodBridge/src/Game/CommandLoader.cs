using System;

namespace AiGodBridge.Game;

internal static class CommandLoader
{
    public static void Load(UpstreamRegistryHook hook, AiGodStartupContext context)
    {
        var log = context.Log;
        foreach (var type in UpstreamRegistryHook.StartupTypes())
        {
            try
            {
                UpstreamRegistryHook.CreateStartup(type).Install(context);
            }
            catch (Exception error)
            {
                log.LogError($"Could not install startup {type.FullName}: {error.GetBaseException().Message}");
            }
        }

        var count = 0;
        foreach (var type in UpstreamRegistryHook.CommandTypes())
        {
            try
            {
                var command = UpstreamRegistryHook.CreateCommand(type, log);
                var (ok, reason, duplicate) = hook.Register(command);
                if (ok)
                    count++;
                else if (duplicate)
                    log.LogWarning(reason);
                else
                    log.LogError($"Could not register {type.FullName}: {reason}");
            }
            catch (Exception error)
            {
                log.LogError($"Could not create command {type.FullName}: {error.GetBaseException().Message}");
            }
        }

        log.LogInfo($"AiGodBridge {AiGodBridgePlugin.Version}: registered {count} commands into WorldBoxBridge");
    }
}
