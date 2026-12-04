using System;
using System.Collections.Generic;
using System.Reflection;
using BepInEx;
using BepInEx.Configuration;
using HarmonyLib;
using UnityEngine;

namespace AiGod.UnlockEverything
{
    /// <summary>
    /// Unlocks every creature, trait (actor/culture/language/subspecies/clan/religion/kingdom),
    /// gene, equipment item and plot, and forces premium powers on.
    ///
    /// It does this by switching on WorldBox's own developer flags
    /// (DebugOption.UnlockAll*), which every unlockable asset checks in
    /// BaseUnlockableAsset.isUnlocked()/isAvailable(). Nothing is written to the
    /// player's progress file or to Steam, so removing the DLL restores the normal game.
    /// </summary>
    [BepInPlugin(PluginGuid, PluginName, PluginVersion)]
    public sealed class UnlockEverythingPlugin : BaseUnityPlugin
    {
        public const string PluginGuid = "ai_god.unlock_everything";
        public const string PluginName = "Unlock Everything";
        public const string PluginVersion = "1.0.0";

        // Resolved by name so a renamed/removed option in a future game build
        // only disables that one flag instead of breaking the plugin.
        private static readonly string[] UnlockFlagNames =
        {
            "UnlockAllTraits",
            "UnlockAllEquipment",
            "UnlockAllGenes",
            "UnlockAllActors",
            "UnlockAllPlots",
        };

        private static readonly List<DebugOption> UnlockFlags = new List<DebugOption>();
        private static FieldInfo _debugDictField;

        internal static ConfigEntry<bool> UnlockAll;
        internal static ConfigEntry<bool> ForcePremium;
        internal static BepInEx.Logging.ManualLogSource Log;

        private float _nextCheck;
        private bool _buttonsRefreshed;

        private void Awake()
        {
            Log = Logger;
            UnlockAll = Config.Bind("General", "UnlockAll", true,
                "Unlock all creatures, traits, genes, equipment and plots (runtime only, save file untouched).");
            ForcePremium = Config.Bind("General", "ForcePremium", true,
                "Force premium powers on.");

            foreach (var name in UnlockFlagNames)
            {
                if (Enum.TryParse(name, out DebugOption opt))
                    UnlockFlags.Add(opt);
                else
                    Logger.LogWarning($"DebugOption.{name} not found in this WorldBox build; skipping.");
            }

            _debugDictField = AccessTools.Field(typeof(DebugConfig), "_dictionary");
            if (_debugDictField == null)
                Logger.LogWarning("DebugConfig._dictionary not found; relying on the DebugConfig.init patch only.");

            try
            {
                new Harmony(PluginGuid).PatchAll(typeof(Patches));
            }
            catch (Exception e)
            {
                Logger.LogError($"Harmony patching failed (polling fallback still active): {e}");
            }

            Logger.LogInfo($"{PluginName} {PluginVersion} loaded ({UnlockFlags.Count} unlock flags).");
        }

        private void Update()
        {
            if (Time.unscaledTime < _nextCheck)
                return;
            _nextCheck = Time.unscaledTime + 2f;

            try
            {
                if (_debugDictField != null && _debugDictField.GetValue(null) == null)
                    return; // game has not initialised DebugConfig yet

                Apply();

                if (!_buttonsRefreshed && global::Config.game_loaded)
                {
                    _buttonsRefreshed = true;
                    PowerButton.checkActorSpawnButtons();
                    Logger.LogInfo("Everything unlocked; power buttons refreshed.");
                }
            }
            catch (Exception e)
            {
                Logger.LogError(e);
                _nextCheck = Time.unscaledTime + 30f;
            }
        }

        internal static void Apply()
        {
            if (UnlockAll.Value)
            {
                foreach (var opt in UnlockFlags)
                {
                    if (!DebugConfig.isOn(opt))
                        DebugConfig.setOption(opt, true, pUpdateSpecialSettings: false);
                }
            }

            if (ForcePremium.Value)
            {
                if (DebugConfig.isOn(DebugOption.DisablePremium))
                    DebugConfig.setOption(DebugOption.DisablePremium, false, pUpdateSpecialSettings: false);
                if (!global::Config.hasPremium)
                    global::Config.hasPremium = true;
            }
        }

        private static class Patches
        {
            // Apply as soon as the game builds its debug-option table, so the first
            // UI pass already sees everything unlocked.
            [HarmonyPostfix]
            [HarmonyPatch(typeof(DebugConfig), nameof(DebugConfig.init))]
            private static void AfterDebugConfigInit()
            {
                try { Apply(); }
                catch (Exception e) { Log?.LogError(e); }
            }
        }
    }
}
