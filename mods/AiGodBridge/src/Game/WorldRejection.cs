using System;

namespace AiGodBridge.Game;

public sealed class WorldRejection : Exception
{
    public WorldRejection(string code, string message) : base(message)
    {
        Code = code;
    }

    public string Code { get; }
}
