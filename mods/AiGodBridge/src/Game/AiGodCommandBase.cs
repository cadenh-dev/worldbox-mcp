using System;
using System.Threading;
using System.Threading.Tasks;
using AiGodBridge.Core;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;
using WorldBoxBridge.Commands.Action;
using WorldBoxBridge.Session;

namespace AiGodBridge.Game;

public abstract class AiGodCommandBase : ICommand
{
    private JObject? _argsSchema;

    public abstract string Name { get; }
    public abstract string Description { get; }
    // Built during registration. Schema must not read game state.
    public abstract JObject Schema { get; }
    public JObject ArgsSchema => (JObject)(_argsSchema
        ?? throw new InvalidOperationException("Command schema has not been initialized.")).DeepClone();
    public abstract CommandCategory Category { get; }
    public virtual bool RequiresMainThread => true;

    internal void InitializeSchema() => _argsSchema = Schema
        ?? throw new InvalidOperationException("Command schema is null.");

    public abstract object Execute(JObject args);

    public Task<object?> ExecuteAsync(JObject args, RequestContext ctx, CancellationToken cancellationToken)
    {
        try
        {
            // Single-token mode ignores RequestContext.
            // Upstream dispatches this synchronous call to Unity's main thread by default.
            return Task.FromResult<object?>(Execute(args));
        }
        catch (ArgError error)
        {
            throw new BridgeRejectionException("BAD_ARGS", error.Message);
        }
        catch (WorldRejection error)
        {
            throw new BridgeRejectionException(error.Code, error.Message);
        }
    }
}
