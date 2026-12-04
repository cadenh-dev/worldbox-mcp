using AiGodBridge.Core;
using AiGodBridge.Core.CameraWork;
using AiGodBridge.Game;
using AiGodBridge.Game.CameraWork;
using Newtonsoft.Json.Linq;
using WorldBoxBridge.Commands;

namespace AiGodBridge.Commands.CameraWork;

internal static class CameraArguments
{
    public const float MaxDuration = 30f;
    // Schema bounds only. The command checks the real map size, which a schema cannot know.
    public const float MaxCoordinate = 100000f;
    private const float MaxZoom = 100000f;
    public static readonly string[] Eases = { "linear", "in_out", "out" };

    public static SchemaBuilder WithZoom(SchemaBuilder schema) =>
        schema.Float("zoom", 0f, MaxZoom, required: false);

    public static float? Zoom(JObject args) => Args.OptionalFloat(args, "zoom", 0f, MaxZoom);

    public static float TileCoordinate(JObject args, string name, int size)
    {
        var value = Args.Float(args, name, -MaxCoordinate, MaxCoordinate);
        if (!CameraFraming.IsOnMap(value, size))
        {
            var min = CameraFraming.MinTileCoordinate;
            var max = CameraFraming.MaxTileCoordinate(size);
            throw new WorldRejection("OUT_OF_BOUNDS",
                System.FormattableString.Invariant($"{name} {value} is outside the map ({min} .. {max})"));
        }

        return value;
    }

    public static float Duration(JObject args, float defaultSeconds) =>
        Args.Float(args, "duration_s", 0f, MaxDuration, defaultSeconds);

    public static void RejectUnknown(JObject args, params string[] allowed)
    {
        foreach (var property in args.Properties())
        {
            if (System.Array.IndexOf(allowed, property.Name) < 0)
                throw new ArgError(property.Name, "unknown argument");
        }
    }
}

[AiGodCommand]
internal sealed class CameraGetCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_get";
    public override string Description => "Read the camera in tile-centered coordinates, with orthographic zoom.";
    public override CommandCategory Category => CommandCategory.Read;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args);
        var director = CameraDirector.Require(world);
        var pose = director.ReadPose();
        return new JObject
        {
            ["x"] = pose.X - global::Actor.sprite_offset.x,
            ["y"] = pose.Y - global::Actor.sprite_offset.y,
            ["zoom"] = pose.Zoom,
            ["follow_actor_id"] = director.FollowActorId is long id ? new JValue(id) : JValue.CreateNull(),
            ["moving"] = director.Moving,
        };
    }
}

[AiGodCommand]
internal sealed class CameraMoveCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_move";
    public override string Description => "Glide to tile-centered coordinates. Integer coordinates target tile centers.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => CameraArguments.WithZoom(new SchemaBuilder()
        .Float("x", -CameraArguments.MaxCoordinate, CameraArguments.MaxCoordinate)
        .Float("y", -CameraArguments.MaxCoordinate, CameraArguments.MaxCoordinate))
        .Float("duration_s", 0, CameraArguments.MaxDuration, required: false)
        .Enum("ease", CameraArguments.Eases, required: false).Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args, "x", "y", "zoom", "duration_s", "ease");

        // WorldTile.posV3 adds this offset to the tile indices. Fractional coordinates
        // let callers return to an arbitrary pose read from camera_get, including map edges.
        var offset = global::Actor.sprite_offset;
        var x = CameraArguments.TileCoordinate(args, "x", global::MapBox.width) + offset.x;
        var y = CameraArguments.TileCoordinate(args, "y", global::MapBox.height) + offset.y;
        var zoom = CameraArguments.Zoom(args);
        var duration = CameraArguments.Duration(args, 2f);
        var ease = Args.Enum(args, "ease", CameraArguments.Eases, "in_out") switch
        {
            "linear" => Ease.Linear,
            "out" => Ease.OutCubic,
            _ => Ease.InOutCubic,
        };

        var director = CameraDirector.Require(world);
        var end = new CameraPose(x, y, zoom.HasValue ? director.LimitZoom(zoom.Value) : director.ReadPose().Zoom);
        director.Move(end, duration, ease);
        return new JObject { ["started"] = true, ["eta_s"] = duration };
    }
}

[AiGodCommand]
internal sealed class CameraFollowCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_follow";
    public override string Description => "Smoothly follow a living actor, with optional orthographic zoom.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => CameraArguments.WithZoom(new SchemaBuilder()
        .Long("actor_id", long.MinValue, long.MaxValue)).Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args, "actor_id", "zoom");
        var id = Args.Long(args, "actor_id", long.MinValue, long.MaxValue);
        var zoom = CameraArguments.Zoom(args);
        var actor = world.units.get(id);
        if (actor == null || !actor.isAlive())
            throw ArgError.NotFound("actor", id);

        var director = CameraDirector.Require(world);
        director.Follow(actor, zoom.HasValue ? director.LimitZoom(zoom.Value) : null);
        return new JObject { ["following"] = true };
    }
}

[AiGodCommand]
internal sealed class CameraStopCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_stop";
    public override string Description => "Stop camera movement, following and shake.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => new SchemaBuilder().Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args);
        CameraDirector.Require(world).Stop();
        return new JObject { ["stopped"] = true };
    }
}

[AiGodCommand]
internal sealed class CameraShakeCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_shake";
    public override string Description => "Add a decaying camera shake on top of the current shot.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => new SchemaBuilder()
        .Float("strength", 0, 1).Float("duration_s", 0, 5).Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args, "strength", "duration_s");
        var strength = Args.Float(args, "strength", 0, 1);
        var duration = Args.Float(args, "duration_s", 0, 5);
        CameraDirector.Require(world).StartShake(strength, duration);
        return new JObject { ["started"] = true };
    }
}

[AiGodCommand]
internal sealed class CameraFitWorldCommand : AiGodCommandBase
{
    public override string Name => "aigod_camera_fit_world";
    public override string Description => "Center and frame the whole map for the current viewport.";
    public override CommandCategory Category => CommandCategory.Control;
    public override JObject Schema => new SchemaBuilder()
        .Float("duration_s", 0, CameraArguments.MaxDuration, required: false).Build();

    public override object Execute(JObject args)
    {
        var world = WorldGuard.RequireWorld();
        CameraArguments.RejectUnknown(args, "duration_s");
        var duration = CameraArguments.Duration(args, 1f);
        var director = CameraDirector.Require(world);
        var end = new CameraPose(global::MapBox.width / 2f, global::MapBox.height / 2f, director.FitZoom());
        director.Move(end, duration, Ease.InOutCubic);
        return new JObject { ["started"] = true };
    }
}
