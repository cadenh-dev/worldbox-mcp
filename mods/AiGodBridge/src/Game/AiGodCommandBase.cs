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
    public abstract string Name { get; }
    public abstract string Description { get; }
    public abstract JObject Schema { get; }
    public JObject ArgsSchema => Schema;
    public virtual CommandCategory Category => CommandCategory.Read;
    public virtual bool RequiresMainThread => true;

    public abstract object Execute(JObject args);

    public Task<object?> ExecuteAsync(JObject args, RequestContext ctx, CancellationToken cancellationToken)
    {
        try
        {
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
