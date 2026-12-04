namespace AiGodBridge.Core.CameraWork;

internal readonly struct ShakeOffset
{
    public ShakeOffset(float x, float y)
    {
        X = x;
        Y = y;
    }

    public float X { get; }
    public float Y { get; }
}

internal sealed class Shake
{
    private const double SamplesPerSecond = 24.0;
    private readonly uint _seed;
    private readonly float _strength;

    public Shake(uint seed, float strength, float duration)
    {
        _seed = seed;
        _strength = strength;
        Duration = duration;
    }

    public float Duration { get; }

    public ShakeOffset At(double elapsed)
    {
        if (elapsed < 0 || elapsed >= Duration)
            return default;

        var strength = _strength * (float)(1.0 - elapsed / Duration);
        var time = elapsed * SamplesPerSecond;
        var sample = (uint)time;
        var blend = (float)(time - sample);
        return new ShakeOffset(
            strength * Interpolate(sample * 2, blend),
            strength * Interpolate(sample * 2 + 1, blend));
    }

    private float Interpolate(uint sample, float blend)
    {
        var start = Noise(sample);
        return start + (Noise(sample + 2) - start) * blend;
    }

    // Mix the seed and sample index to produce repeatable, independent axes.
    private float Noise(uint sample)
    {
        unchecked
        {
            var value = _seed + 0x9e3779b9u * (sample + 1);
            value = (value ^ (value >> 16)) * 0x7feb352du;
            value = (value ^ (value >> 15)) * 0x846ca68bu;
            value ^= value >> 16;
            return (value >> 8) / 8388608f - 1f;
        }
    }
}
