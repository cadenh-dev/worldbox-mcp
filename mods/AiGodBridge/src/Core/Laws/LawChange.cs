namespace AiGodBridge.Core.Laws;

/// <summary>Why a law change cannot happen at all.</summary>
public enum LawRefusal
{
    /// <summary>The change is allowed.</summary>
    None,

    /// <summary>The law needs the game's premium version, which is not active.</summary>
    Premium,

    /// <summary>The law can never be turned off, and off is what the caller asked for.</summary>
    CannotTurnOff,
}

/// <summary>
/// The switch value a law set stores, which side effect hooks to run, and whether the
/// change is refused outright.
/// </summary>
public readonly struct LawChangePlan
{
    public LawChangePlan(bool value, bool changed, bool runEnabledHook,
        LawRefusal refusal = LawRefusal.None)
    {
        Value = value;
        Changed = changed;
        RunEnabledHook = runEnabledHook;
        Refusal = refusal;
    }

    /// <summary>The value to store in the law's option.</summary>
    public bool Value { get; }

    /// <summary>True when the stored value differs from the current one.</summary>
    public bool Changed { get; }

    /// <summary>True when the law goes from off to on, so `on_state_enabled` runs.</summary>
    public bool RunEnabledHook { get; }

    /// <summary>Why the change is refused, or <see cref="LawRefusal.None"/>.</summary>
    public LawRefusal Refusal { get; }

    /// <summary>True when the caller gets an error instead of a stored value.</summary>
    public bool Refused => Refusal != LawRefusal.None;
}

public static class LawChange
{
    /// <summary>
    /// Plans one law set the way the laws window clicks it. A premium law cannot move
    /// without premium (`WorldLawElement.click` opens the premium window instead). A law
    /// that can never be turned off refuses an off request rather than silently keeping
    /// it on, and otherwise only ever turns on.
    /// </summary>
    public static LawChangePlan Plan(bool current, bool requested, bool canTurnOff,
        bool requiresPremium = false, bool premiumActive = true)
    {
        if (requiresPremium && !premiumActive)
            return new LawChangePlan(current, false, false, LawRefusal.Premium);
        if (!canTurnOff && !requested)
            return new LawChangePlan(current, false, false, LawRefusal.CannotTurnOff);

        var value = canTurnOff ? requested : true;
        return new LawChangePlan(value, value != current, value && !current);
    }
}
