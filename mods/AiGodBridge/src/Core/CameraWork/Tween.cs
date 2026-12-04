namespace AiGodBridge.Core.CameraWork;

internal readonly struct CameraPose
{
    public CameraPose(float x, float y, float zoom)
    {
        X = x;
        Y = y;
        Zoom = zoom;
    }

    public float X { get; }
    public float Y { get; }
    public float Zoom { get; }

    public CameraPose LerpTo(CameraPose end, float t) => new(
        X + (end.X - X) * t,
        Y + (end.Y - Y) * t,
        Zoom + (end.Zoom - Zoom) * t);
}

internal sealed class Tween
{
    private readonly CameraPose _start;
    private readonly CameraPose _end;
    private readonly Ease _ease;

    public Tween(CameraPose start, CameraPose end, float duration, Ease ease)
    {
        _start = start;
        _end = end;
        Duration = duration;
        _ease = ease;
    }

    public float Duration { get; }

    public CameraPose At(double elapsed)
    {
        if (elapsed >= Duration)
            return _end;
        if (elapsed <= 0)
            return _start;
        return _start.LerpTo(_end, Easing.Apply(_ease, (float)(elapsed / Duration)));
    }
}
