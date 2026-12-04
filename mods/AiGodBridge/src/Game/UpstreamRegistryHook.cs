using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using AiGodBridge.Core;
using BepInEx.Bootstrap;
using BepInEx.Logging;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Game;

internal sealed class UpstreamRegistryHook
{
    public const string PluginGuid = "com.fullya99.worldbox-mcp.bridge";

    private readonly object _registry;
    private readonly MethodInfo _register;

    private UpstreamRegistryHook(object registry, MethodInfo register)
    {
        _registry = registry;
        _register = register;
    }

    public static (bool Ok, string Reason) Connect(out UpstreamRegistryHook? hook)
    {
        hook = null;
        var member = $"Chainloader.PluginInfos[{PluginGuid}].Instance";
        try
        {
            var plugin = Chainloader.PluginInfos[PluginGuid].Instance;
            if (plugin == null)
                return (false, $"{member} is missing");

            member = "Plugin._bridge";
            var bridge = ReadPrivateField(plugin, "_bridge");
            if (bridge == null)
                return (false, $"{member} is missing or null");

            member = "HttpBridge._registry";
            var registry = ReadPrivateField(bridge, "_registry");
            if (registry == null)
                return (false, $"{member} is missing or null");

            member = "CommandRegistry.Register(ICommand)";
            var register = registry.GetType().GetMethod("Register", BindingFlags.Instance | BindingFlags.Public,
                binder: null, types: new[] { typeof(ICommand) }, modifiers: null);
            if (register == null)
                return (false, $"{member} is missing");

            hook = new UpstreamRegistryHook(registry, register);
            return (true, "");
        }
        catch (Exception error)
        {
            return (false, $"{member}: {error.GetBaseException().Message}");
        }
    }

    public (bool Ok, string Reason, bool Duplicate) Register(ICommand command)
    {
        try
        {
            _register.Invoke(_registry, new object[] { command });
            return (true, "", false);
        }
        catch (TargetInvocationException error) when (error.InnerException is InvalidOperationException duplicate
            && duplicate.Message.StartsWith("Duplicate command name:", StringComparison.Ordinal))
        {
            return (false, duplicate.Message, true);
        }
        catch (Exception error)
        {
            return (false, $"CommandRegistry.Register(ICommand): {error.GetBaseException().Message}", false);
        }
    }

    public static IEnumerable<Type> StartupTypes() => FindImplementations<IAiGodStartup>();

    public static IEnumerable<Type> CommandTypes() =>
        FindImplementations<ICommand>().Where(type => type.IsDefined(typeof(AiGodCommandAttribute), false));

    public static IAiGodStartup CreateStartup(Type type) => (IAiGodStartup)Activator.CreateInstance(type)!;

    public static ICommand CreateCommand(Type type, ManualLogSource log)
    {
        var constructor = type.GetConstructor(new[] { typeof(ManualLogSource) });
        return (ICommand)(constructor == null
            ? Activator.CreateInstance(type)!
            : constructor.Invoke(new object[] { log }));
    }

    private static object? ReadPrivateField(object owner, string name) =>
        owner.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic)?.GetValue(owner);

    private static IEnumerable<Type> FindImplementations<T>() =>
        typeof(AiGodBridgePlugin).Assembly.GetTypes()
            .Where(type => type.IsClass && !type.IsAbstract && !type.ContainsGenericParameters
                && typeof(T).IsAssignableFrom(type))
            .OrderBy(type => type.FullName, StringComparer.Ordinal);
}
