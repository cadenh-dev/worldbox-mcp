using System;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using AiGodBridge.Core;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;
using WorldBoxBridge.Session;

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

        var count = 0;
        foreach (var type in types)
        {
            try
            {
                if (type == typeof(CommandWithCachedSchema) || !UpstreamRegistryHook.IsCommand(type))
                    continue;

                if (!type.IsDefined(typeof(AiGodCommandAttribute), false))
                {
                    log.LogWarning($"Command {type.FullName} is missing [AiGodCommand]");
                    continue;
                }

                if (type.ContainsGenericParameters)
                    continue;

                var command = UpstreamRegistryHook.CreateCommand(type, log);
                if (command is AiGodCommandBase baseCommand)
                    baseCommand.InitializeSchema();
                else
                    command = new CommandWithCachedSchema(command);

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
                log.LogError($"Could not prepare command {type.FullName}: {error.ToString()}");
            }
        }

        log.LogInfo($"AiGodBridge {AiGodBridgePlugin.Version}: registered {count} commands into WorldBoxBridge");
    }

    private sealed class CommandWithCachedSchema : ICommand
    {
        private readonly ICommand _command;
        private readonly JObject _argsSchema;

        public CommandWithCachedSchema(ICommand command)
        {
            _command = command;
            _argsSchema = command.ArgsSchema ?? throw new InvalidOperationException("Command schema is null.");
        }

        public string Name => _command.Name;
        public CommandCategory Category => _command.Category;
        public string Description => _command.Description;
        public JObject ArgsSchema => (JObject)_argsSchema.DeepClone();
        public bool RequiresMainThread => _command.RequiresMainThread;

        public Task<object?> ExecuteAsync(JObject args, RequestContext ctx, CancellationToken cancellationToken) =>
            _command.ExecuteAsync(args, ctx, cancellationToken);
    }
}
