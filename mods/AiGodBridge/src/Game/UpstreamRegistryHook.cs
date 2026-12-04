using System;
using System.Linq;
using System.Reflection;
using BepInEx.Bootstrap;
using BepInEx.Logging;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Game;

internal readonly struct HookResult
{
    public HookResult(bool ok, string reason = "", bool duplicate = false)
    {
        Ok = ok;
        Reason = reason;
        Duplicate = duplicate;
    }

    public bool Ok { get; }
    public string Reason { get; }
    public bool Duplicate { get; }
}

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

    public static HookResult Connect(out UpstreamRegistryHook? hook)
    {
        hook = null;
        var member = $"Chainloader.PluginInfos[{PluginGuid}].Instance";
        try
        {
            var plugin = Chainloader.PluginInfos[PluginGuid].Instance;
            if (plugin is null)
                return new HookResult(false, $"{member} is missing");

            member = "Plugin._bridge";
            var bridge = ReadPrivateField(plugin, "_bridge");
            if (bridge == null)
                return new HookResult(false, $"{member} is missing or null");

            member = "HttpBridge._registry";
            var registry = ReadPrivateField(bridge, "_registry");
            if (registry == null)
                return new HookResult(false, $"{member} is missing or null");

            member = "CommandRegistry.Register(ICommand)";
            var register = registry.GetType().GetMethod("Register", BindingFlags.Instance | BindingFlags.Public,
                binder: null, types: new[] { typeof(ICommand) }, modifiers: null);
            if (register == null)
                return new HookResult(false, $"{member} is missing");

            hook = new UpstreamRegistryHook(registry, register);
            return new HookResult(true);
        }
        catch (Exception error)
        {
            return new HookResult(false, $"{member}: {error.ToString()}");
        }
    }

    // Registration can race upstream's HTTP listener at boot.
    public HookResult Register(ICommand command)
    {
        try
        {
            _register.Invoke(_registry, new object[] { command });
            return new HookResult(true);
        }
        catch (TargetInvocationException error) when (error.InnerException is InvalidOperationException duplicate
            && duplicate.Message.StartsWith("Duplicate command name:", StringComparison.Ordinal))
        {
            return new HookResult(false, duplicate.Message, duplicate: true);
        }
        catch (Exception error)
        {
            return new HookResult(false, $"CommandRegistry.Register(ICommand): {error.ToString()}");
        }
    }

    public static Type[] GetLoadableTypes(ManualLogSource log)
    {
        try
        {
            return typeof(AiGodBridgePlugin).Assembly.GetTypes();
        }
        catch (ReflectionTypeLoadException error)
        {
            log.LogError($"Could not load all AiGodBridge types: {error.ToString()}");
            foreach (var loaderError in error.LoaderExceptions)
            {
                if (loaderError != null)
                    log.LogError(loaderError.ToString());
            }
            return error.Types.OfType<Type>().ToArray();
        }
        catch (Exception error)
        {
            log.LogError($"Could not load AiGodBridge types: {error.ToString()}");
            return Array.Empty<Type>();
        }
    }

    public static bool IsStartup(Type type) => IsImplementation<IAiGodStartup>(type);

    public static bool IsCommand(Type type) =>
        type.IsClass && !type.IsAbstract && typeof(ICommand).IsAssignableFrom(type);

    public static IAiGodStartup CreateStartup(Type type) => (IAiGodStartup)Activator.CreateInstance(type)!;

    public static ICommand CreateCommand(Type type, ManualLogSource log)
    {
        var constructor = type.GetConstructor(new[] { typeof(ManualLogSource) });
        return (ICommand)(constructor == null
            ? Activator.CreateInstance(type)!
            : constructor.Invoke(new object[] { log }));
    }

    private static object? ReadPrivateField(object owner, string name) =>
        owner.GetType().GetField(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            ?.GetValue(owner);

    private static bool IsImplementation<T>(Type type) =>
        type.IsClass && !type.IsAbstract && !type.ContainsGenericParameters && typeof(T).IsAssignableFrom(type);
}
