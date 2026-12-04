using System;

namespace AiGodBridge.Core;

public sealed class ArgError : Exception
{
    public ArgError(string field, string message) : base($"{field}: {message}")
    {
        Field = field;
    }

    private ArgError(string message) : base(message)
    {
    }

    public string Field { get; } = "";

    public static ArgError NotFound(string kind, long id) =>
        new(FormattableString.Invariant($"{kind} {id} not found"));
}
