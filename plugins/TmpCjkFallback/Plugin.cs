// Adds a Windows CJK font as a TextMeshPro fallback, so glyphs the game font lacks stop boxing.
// STATUS.md open item #4. Needs TMP_FontAsset.CreateFontAsset to survive IL2CPP stripping.
using System;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using Il2CppInterop.Runtime;
using TMPro;
using UnityEngine;
using UnityEngine.TextCore.LowLevel;
using FontList = Il2CppSystem.Collections.Generic.List<TMPro.TMP_FontAsset>;

namespace RpgtTmpCjkFallback
{
    [BepInPlugin("rpgt.tmp-cjk-fallback", "RPGT TMP CJK Fallback", "0.1.0")]
    public class Plugin : BasePlugin
    {
        internal static ManualLogSource L;
        internal static ConfigEntry<string> Family, Style, FontFile;

        public override void Load()
        {
            L = Log;
            Family = Config.Bind("Font", "Family", "Microsoft JhengHei", "Windows font family used as fallback.");
            Style = Config.Bind("Font", "Style", "Regular", "Style of that family.");
            FontFile = Config.Bind("Font", "File", @"C:\Windows\Fonts\msjh.ttc", "Tried when the family lookup fails.");
            AddComponent<FallbackRunner>();
        }
    }

    public class FallbackRunner : MonoBehaviour
    {
        public FallbackRunner(IntPtr ptr) : base(ptr) { }

        private TMP_FontAsset _fallback;
        private bool _failed, _global;
        private float _next;

        private void Update()
        {
            if (_failed || Time.unscaledTime < _next)
                return;
            _next = Time.unscaledTime + 1f;  // fonts load with scenes; rescan cheaply
            if (_fallback == null && !Create())
                return;
            Patch();
        }

        private bool Create()
        {
            try
            {
                _fallback = TMP_FontAsset.CreateFontAsset(Plugin.Family.Value, Plugin.Style.Value, 90);
            }
            catch (Exception e)
            {
                Plugin.L.LogWarning("family lookup failed: " + e.Message);
            }
            if (_fallback == null)
            {
                try
                {
                    _fallback = TMP_FontAsset.CreateFontAsset(Plugin.FontFile.Value, 0, 90, 9,
                                                              GlyphRenderMode.SDFAA, 2048, 2048);
                }
                catch (Exception e)
                {
                    Plugin.L.LogWarning("font file failed: " + e.Message);
                }
            }
            if (_fallback == null)
            {
                _failed = true;
                Plugin.L.LogError("could not create a fallback font; glyph boxes will remain");
                return false;
            }
            _fallback.name = "RPGT fallback " + Plugin.Family.Value;
            _fallback.isMultiAtlasTexturesEnabled = true;  // one atlas holds only a few hundred CJK glyphs
            _fallback.hideFlags = HideFlags.HideAndDontSave;  // survive scene unloads
            Plugin.L.LogInfo("fallback font created: " + _fallback.name);
            return true;
        }

        private bool Has(FontList list)
        {
            for (int i = 0; i < list.Count; i++)
            {
                var f = list[i];
                if (f != null && f.Pointer == _fallback.Pointer)
                    return true;
            }
            return false;
        }

        private void Patch()
        {
            var all = Resources.FindObjectsOfTypeAll(Il2CppType.Of<TMP_FontAsset>());
            for (int i = 0; i < all.Length; i++)
            {
                var fa = all[i].TryCast<TMP_FontAsset>();
                if (fa == null || fa.Pointer == _fallback.Pointer)
                    continue;
                var table = fa.fallbackFontAssetTable;
                if (table == null)
                {
                    table = new FontList();
                    fa.fallbackFontAssetTable = table;
                }
                if (Has(table))
                    continue;
                table.Add(_fallback);
                Plugin.L.LogInfo("fallback added to " + fa.name);
            }
            if (_global)
                return;
            try  // TMP_Settings may not be loaded yet; retried next scan
            {
                var g = TMP_Settings.fallbackFontAssets;
                if (g != null)
                {
                    if (!Has(g))
                        g.Add(_fallback);
                    _global = true;
                    Plugin.L.LogInfo("fallback added to TMP_Settings");
                }
            }
            catch (Exception)
            {
            }
        }
    }
}
