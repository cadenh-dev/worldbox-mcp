using System;

namespace AiGodBridge.Core;

public sealed class ArgError : Exception
{
    public ArgError(string field, string message) : base($"{field}: {message}")
    {
        Field = field;
    }

    public string Field { get; }
}
