namespace AiGodBridge.Core.Laws;

/// <summary>
/// The switch value a law set stores, and which side effect hooks to run.
/// </summary>
public readonly struct LawChangePlan
{
    public LawChangePlan(bool value, bool changed, bool runEnabledHook)
    {
        Value = value;
        Changed = changed;
        RunEnabledHook = runEnabledHook;
    }

    /// <summary>The value to store in the law's option.</summary>
    public bool Value { get; }

    /// <summary>True when the stored value differs from the current one.</summary>
    public bool Changed { get; }

    /// <summary>True when the law goes from off to on, so `on_state_enabled` runs.</summary>
    public bool RunEnabledHook { get; }
}

public static class LawChange
{
    /// <summary>
    /// Plans one law set the way the laws window clicks it: a law with
    /// <paramref name="canTurnOff"/> false only ever turns on, and a click on an
    /// already on law leaves it on.
    /// </summary>
    public static LawChangePlan Plan(bool current, bool requested, bool canTurnOff)
    {
        var value = canTurnOff ? requested : current || requested;
        return new LawChangePlan(value, value != current, value && !current);
    }
}
