// Universal BepInEx 5 (Mono) TextMeshPro CJK fallback plugin.
// Uses reflection so it works across Unity 2018-Unity 6 (x86/x64) without
// hard-linking a specific Unity.TextMeshPro.dll version, and stays idle on
// legacy-UGUI-only games that do not load TextMeshPro.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using BepInEx;
using BepInEx.Configuration;
using UnityEngine;

namespace RpgtTmpCjkFallback
{
    [BepInPlugin("rpgt.tmp-cjk-fallback", "RPGT TMP CJK Fallback", "0.2.9")]
    public class Plugin : BaseUnityPlugin
    {
        private ConfigEntry<string> _family, _style, _fontFile, _fallbackFiles;

        private Type _tmpFontType;
        private Type _tmpSettingsType;
        private Type _tmpTextType;
        private Type _tmpSubMeshUiType;
        private Type _tcFontType;
        private Type _glyphRenderModeType;
        private PropertyInfo _propTable, _propMultiAtlas, _propGlobalFallbacks;
        private PropertyInfo _propMaterial, _propAtlasTex, _propAtlasPop;
        private PropertyInfo _tcPropTable, _tcPropMultiAtlas;
        private FieldInfo _fieldTable, _tcFieldTable;

        private UnityEngine.Object _fallback;
        private UnityEngine.Object _tcFallback;
        private bool _failed, _global, _tcDone, _loggedSubMesh;
        private float _next;
        private int _scanCount;

        private void Awake()
        {
            _family = Config.Bind("Font", "Family", "Microsoft JhengHei",
                "Primary Windows font family used as TMP fallback.");
            _style = Config.Bind("Font", "Style", "Regular",
                "Style of that family.");
            _fontFile = Config.Bind("Font", "File", @"C:\Windows\Fonts\msjh.ttc",
                "Primary font file tried when family lookup fails.");
            _fallbackFiles = Config.Bind("Font", "FallbackFiles",
                @"C:\Windows\Fonts\msyh.ttc;C:\Windows\Fonts\msgothic.ttc;C:\Windows\Fonts\malgun.ttf",
                "Semicolon-separated extra font files tried if File is missing.");
        }

        private void Update()
        {
            if (_failed || Time.unscaledTime < _next)
                return;
            _next = Time.unscaledTime + 1f;

            if (_tmpFontType == null && !ResolveTmpTypes())
            {
                if (++_scanCount > 30)  // 30s without TMP loaded -> likely legacy UGUI only
                {
                    _failed = true;
                    Logger.LogInfo("TextMeshPro not detected; fallback idle.");
                }
                return;
            }

            if (_fallback == null && !CreateFallback())
                return;

            PatchAll();
            PatchTextCore();
            if (!_loggedSubMesh)
                LogSubMeshStatus();
        }

        private bool ResolveTmpTypes()
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (_tmpFontType == null)
                    _tmpFontType = asm.GetType("TMPro.TMP_FontAsset", false);
                if (_tmpSettingsType == null)
                    _tmpSettingsType = asm.GetType("TMPro.TMP_Settings", false);
                if (_tmpTextType == null)
                    _tmpTextType = asm.GetType("TMPro.TMP_Text", false);
                if (_tmpSubMeshUiType == null)
                    _tmpSubMeshUiType = asm.GetType("TMPro.TMP_SubMeshUI", false);
                if (_tcFontType == null)
                    _tcFontType = asm.GetType("UnityEngine.TextCore.Text.FontAsset", false);
                if (_glyphRenderModeType == null)
                    _glyphRenderModeType = asm.GetType("UnityEngine.TextCore.LowLevel.GlyphRenderMode", false);
            }
            if (_tmpFontType == null && _tcFontType == null)
                return false;

            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            if (_tmpFontType != null)
            {
                _propTable = _tmpFontType.GetProperty("fallbackFontAssetTable", bf);
                _fieldTable = _tmpFontType.GetField("fallbackFontAssetTable", bf);
                _propMultiAtlas = _tmpFontType.GetProperty("isMultiAtlasTexturesEnabled", bf);
                _propMaterial = _tmpFontType.GetProperty("material", bf);
                _propAtlasTex = _tmpFontType.GetProperty("atlasTexture", bf);
                _propAtlasPop = _tmpFontType.GetProperty("atlasPopulationMode", bf);
            }
            if (_tmpSettingsType != null)
            {
                _propGlobalFallbacks = _tmpSettingsType.GetProperty(
                    "fallbackFontAssets", BindingFlags.Public | BindingFlags.Static);
            }
            if (_tcFontType != null)
            {
                _tcPropTable = _tcFontType.GetProperty("fallbackFontAssetTable", bf);
                _tcFieldTable = _tcFontType.GetField("fallbackFontAssetTable", bf);
                _tcPropMultiAtlas = _tcFontType.GetProperty("isMultiAtlasTexturesEnabled", bf);
            }
            return true;
        }

        private bool CreateFallback()
        {
            // 0) Reuse prebuilt TMP AssetBundle font loaded by XUnity (FallbackFontTextMeshPro) if present
            if (_propGlobalFallbacks != null)
            {
                try
                {
                    var g = _propGlobalFallbacks.GetValue(null, null) as IList;
                    if (g != null)
                    {
                        for (int i = 0; i < g.Count; i++)
                        {
                            var f = g[i] as UnityEngine.Object;
                            if (f != null && f.name.StartsWith("tmp_zh_"))
                            {
                                _fallback = f;
                                Logger.LogInfo("reusing prebuilt bundle font from TMP_Settings: " + f.name);
                                return true;
                            }
                        }
                    }
                }
                catch (Exception) { }
            }

            // 0b) Load prebuilt bundle from BepInEx\fonts\ post-boot (in case XUnity's Chainloader-time load failed)
            _fallback = TryLoadBundledFont();
            if (_fallback != null)
                return true;

            // 1) Explicit font file + universal fallback file chain (FreeType SDFAA, 2048x2048)
            var files = new List<string>();
            if (!string.IsNullOrEmpty(_fontFile.Value))
                files.Add(_fontFile.Value.Trim());
            if (!string.IsNullOrEmpty(_fallbackFiles.Value))
            {
                foreach (var p in _fallbackFiles.Value.Split(';'))
                {
                    var trimmed = p.Trim();
                    if (!string.IsNullOrEmpty(trimmed) && !files.Contains(trimmed))
                        files.Add(trimmed);
                }
            }
            foreach (var path in files)
            {
                if (!File.Exists(path))
                    continue;
                _fallback = TryCreateByFile(path);
                if (_fallback != null)
                    break;
            }

            // 2) OS font family + style (Unity 2021+ / TMP 3+ DynamicOS)
            if (_fallback == null)
                _fallback = TryCreateByFamily(_family.Value, _style.Value);

            // 3) UnityEngine.Font OS dynamic font -> TMP_FontAsset.CreateFontAsset(Font) (older TMP)
            if (_fallback == null)
                _fallback = TryCreateFromOsFont();

            if (_fallback == null)
            {
                _failed = true;
                Logger.LogError("could not create a TMP fallback font; glyph boxes may remain");
                return false;
            }

            _fallback.name = "RPGT fallback " + _family.Value;
            try
            {
                if (_propMultiAtlas != null && _propMultiAtlas.CanWrite)
                    _propMultiAtlas.SetValue(_fallback, true, null);
            }
            catch (Exception) { }
            _fallback.hideFlags = HideFlags.HideAndDontSave;
            WarmupFallback();
            EnsureFallbackMaterial();
            LogFallbackInfo();
            return true;
        }

        private void WarmupFallback()
        {
            const string sample =
                "的一是在不了有和人這中大為上個國我以要他時來用們生到作地於出就分對成會可主發年動同工也能下過子說產種面而方後多定行學法所民得經" +
                "你嗎呢吧啊哦喔嗯唉醬";
            try
            {
                foreach (var m in _tmpFontType.GetMethods(BindingFlags.Public | BindingFlags.Instance))
                {
                    if (m.Name != "TryAddCharacters")
                        continue;
                    var ps = m.GetParameters();
                    if (ps.Length < 1 || ps[0].ParameterType != typeof(string))
                        continue;
                    object[] args;
                    if (ps.Length == 1)
                        args = new object[] { sample };
                    else if (ps.Length == 2 && ps[1].ParameterType == typeof(string).MakeByRefType())
                        args = new object[] { sample, null };
                    else if (ps.Length == 3 && ps[1].ParameterType == typeof(string).MakeByRefType()
                             && ps[2].ParameterType == typeof(bool))
                        args = new object[] { sample, null, false };
                    else
                        continue;

                    var ok = m.Invoke(_fallback, args);
                    var missing = (ps.Length >= 2 && args[1] != null) ? ((string)args[1]).Length : 0;
                    Logger.LogInfo(string.Format("warmup TryAddCharacters({0}p) -> {1} (missing={2})",
                        ps.Length, ok, missing));
                    return;
                }
                Logger.LogWarning("warmup: no string TryAddCharacters overload found");
            }
            catch (Exception e)
            {
                Logger.LogWarning("warmup failed: " + InnerMessage(e));
            }
        }

        private void EnsureFallbackMaterial()
        {
            try
            {
                var tex = _propAtlasTex != null ? _propAtlasTex.GetValue(_fallback, null) as Texture : null;
                Material donor = null;
                var all = Resources.FindObjectsOfTypeAll(_tmpFontType);
                for (int i = 0; i < all.Length; i++)
                {
                    var fa = all[i];
                    if (fa == null || ReferenceEquals(fa, _fallback))
                        continue;
                    var m = _propMaterial != null ? _propMaterial.GetValue(fa, null) as Material : null;
                    if (m != null && m.shader != null && m.shader.isSupported)
                    {
                        Logger.LogInfo(string.Format("game font {0}: shader={1}", fa.name, m.shader.name));
                        if (donor == null || !fa.name.StartsWith("LiberationSans"))
                            donor = m;
                    }
                }
                if (donor != null)
                {
                    SyncMaterialFromDonor(donor);
                    return;
                }
            }
            catch (Exception e)
            {
                Logger.LogWarning("material check failed: " + InnerMessage(e));
            }
        }

        private void SyncMaterialFromDonor(Material donor)
        {
            var tex = _propAtlasTex != null ? _propAtlasTex.GetValue(_fallback, null) as Texture : null;
            var fixedMat = new Material(donor);
            if (tex != null)
            {
                fixedMat.SetTexture("_MainTex", tex);
                if (fixedMat.HasProperty("_TextureWidth"))
                    fixedMat.SetFloat("_TextureWidth", tex.width);
                if (fixedMat.HasProperty("_TextureHeight"))
                    fixedMat.SetFloat("_TextureHeight", tex.height);
            }
            fixedMat.hideFlags = HideFlags.HideAndDontSave;
            if (_propMaterial != null && _propMaterial.CanWrite)
                _propMaterial.SetValue(_fallback, fixedMat, null);
            Logger.LogInfo("synced fallback material from shader: " + donor.shader.name);
        }

        private void LogSubMeshStatus()
        {
            if (_tmpSubMeshUiType == null)
                return;
            try
            {
                var subs = Resources.FindObjectsOfTypeAll(_tmpSubMeshUiType);
                if (subs == null || subs.Length == 0)
                    return;
                _loggedSubMesh = true;
                Logger.LogInfo("TMP_SubMeshUI count: " + subs.Length);
                for (int i = 0; i < subs.Length; i++)
                {
                    var s = subs[i] as MonoBehaviour;
                    if (s == null) continue;
                    var pFa = _tmpSubMeshUiType.GetProperty("fontAsset");
                    var pMat = _tmpSubMeshUiType.GetProperty("sharedMaterial");
                    var pMfr = _tmpSubMeshUiType.GetProperty("materialForRendering");
                    var pMesh = _tmpSubMeshUiType.GetProperty("mesh");
                    var pCr = _tmpSubMeshUiType.GetProperty("canvasRenderer");
                    var fa = pFa != null ? pFa.GetValue(s, null) as UnityEngine.Object : null;
                    var mat = pMat != null ? pMat.GetValue(s, null) as Material : null;
                    var mfr = pMfr != null ? pMfr.GetValue(s, null) as Material : null;
                    var mesh = pMesh != null ? pMesh.GetValue(s, null) as Mesh : null;
                    var cr = pCr != null ? pCr.GetValue(s, null) as CanvasRenderer : null;
                    var tex = mfr != null ? mfr.GetTexture("_MainTex") : (mat != null ? mat.GetTexture("_MainTex") : null);
                    Logger.LogInfo(string.Format(
                        "  sub[{0}] active={1} fa={2} shader={3} tex={4} verts={5} crAlpha={6} crCull={7}",
                        i,
                        s.gameObject.activeInHierarchy,
                        fa != null ? fa.name : "null",
                        (mfr != null && mfr.shader != null) ? mfr.shader.name : "null",
                        tex != null ? (tex.width + "x" + tex.height) : "null",
                        mesh != null ? mesh.vertexCount : -1,
                        cr != null ? cr.GetAlpha().ToString("F2") : "?",
                        cr != null ? cr.cull.ToString() : "?"));
                }
            }
            catch (Exception e)
            {
                Logger.LogWarning("LogSubMeshStatus failed: " + InnerMessage(e));
            }
        }

        private void LogFallbackInfo()
        {
            try
            {
                var mat = _propMaterial != null ? _propMaterial.GetValue(_fallback, null) as Material : null;
                var tex = _propAtlasTex != null ? _propAtlasTex.GetValue(_fallback, null) as Texture : null;
                var pop = _propAtlasPop != null ? _propAtlasPop.GetValue(_fallback, null) : null;
                Logger.LogInfo(string.Format(
                    "fallback font created: {0} (pop={1}, tex={2}, shader={3})",
                    _fallback.name,
                    pop ?? "?",
                    tex != null ? tex.width + "x" + tex.height : "null",
                    (mat != null && mat.shader != null) ? mat.shader.name : "null"));
            }
            catch (Exception)
            {
                Logger.LogInfo("fallback font created: " + _fallback.name);
            }
        }

        private UnityEngine.Object TryLoadBundledFont()
        {
            try
            {
                var fontsDir = Path.Combine(Paths.BepInExRootPath, "fonts");
                if (!Directory.Exists(fontsDir))
                    return null;
                var preferHans = (_family.Value ?? "").IndexOf("YaHei", StringComparison.OrdinalIgnoreCase) >= 0;
                var candidates = preferHans
                    ? new[] { "tmp_zh_hans", "tmp_zh_hant" }
                    : new[] { "tmp_zh_hant", "tmp_zh_hans" };
                Type abType = null;
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    abType = asm.GetType("UnityEngine.AssetBundle", false);
                    if (abType != null) break;
                }
                if (abType == null)
                    return null;
                var mLoad = abType.GetMethod("LoadFromFile", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(string) }, null);
                var mAll = abType.GetMethod("LoadAllAssets", BindingFlags.Public | BindingFlags.Instance, null, new[] { typeof(Type) }, null);
                if (mLoad == null || mAll == null)
                    return null;
                foreach (var name in candidates)
                {
                    var p = Path.Combine(fontsDir, name);
                    if (!File.Exists(p))
                        continue;
                    var ab = mLoad.Invoke(null, new object[] { p });
                    if (ab == null)
                    {
                        Logger.LogWarning("post-boot AssetBundle.LoadFromFile returned null: " + p);
                        continue;
                    }
                    var assets = mAll.Invoke(ab, new object[] { _tmpFontType }) as UnityEngine.Object[];
                    if (assets != null && assets.Length > 0 && assets[0] != null)
                    {
                        var fa = assets[0];
                        fa.hideFlags = HideFlags.HideAndDontSave;
                        Logger.LogInfo("loaded prebuilt bundle font post-boot: " + fa.name);
                        return fa;
                    }
                }
            }
            catch (Exception e)
            {
                Logger.LogWarning("TryLoadBundledFont failed: " + InnerMessage(e));
            }
            return null;
        }

        private UnityEngine.Object TryCreateByFamily(string family, string style)
        {
            if (string.IsNullOrEmpty(family))
                return null;
            try
            {
                var m = _tmpFontType.GetMethod("CreateFontAsset",
                    BindingFlags.Public | BindingFlags.Static, null,
                    new[] { typeof(string), typeof(string), typeof(int) }, null);
                if (m != null)
                    return m.Invoke(null, new object[] { family, style ?? "Regular", 90 }) as UnityEngine.Object;
            }
            catch (Exception e)
            {
                Logger.LogWarning("family lookup failed: " + InnerMessage(e));
            }
            return null;
        }

        private UnityEngine.Object TryCreateByFile(string path)
        {
            if (_glyphRenderModeType == null)
                return null;
            try
            {
                var m = _tmpFontType.GetMethod("CreateFontAsset",
                    BindingFlags.Public | BindingFlags.Static, null,
                    new[] {
                        typeof(string), typeof(int), typeof(int), typeof(int),
                        _glyphRenderModeType, typeof(int), typeof(int)
                    }, null);
                if (m == null)
                    return null;
                object sdfaa;
                try { sdfaa = Enum.Parse(_glyphRenderModeType, "SDFAA"); }
                catch (Exception) { sdfaa = Enum.ToObject(_glyphRenderModeType, 4165); }
                return m.Invoke(null, new object[] { path, 0, 90, 9, sdfaa, 2048, 2048 }) as UnityEngine.Object;
            }
            catch (Exception e)
            {
                Logger.LogWarning("font file failed (" + path + "): " + InnerMessage(e));
            }
            return null;
        }

        private UnityEngine.Object TryCreateFromOsFont()
        {
            try
            {
                var names = new List<string>();
                if (!string.IsNullOrEmpty(_family.Value))
                    names.Add(_family.Value);
                foreach (var n in new[] { "Microsoft JhengHei", "Microsoft YaHei", "MS Gothic", "Malgun Gothic", "Arial Unicode MS" })
                {
                    if (!names.Contains(n))
                        names.Add(n);
                }
                var font = Font.CreateDynamicFontFromOSFont(names.ToArray(), 90);
                if (font == null)
                    return null;
                var m = _tmpFontType.GetMethod("CreateFontAsset",
                    BindingFlags.Public | BindingFlags.Static, null,
                    new[] { typeof(Font) }, null);
                if (m != null)
                    return m.Invoke(null, new object[] { font }) as UnityEngine.Object;
            }
            catch (Exception e)
            {
                Logger.LogWarning("OS dynamic font fallback failed: " + InnerMessage(e));
            }
            return null;
        }

        private IList GetTable(object fa)
        {
            if (_propTable != null)
                return _propTable.GetValue(fa, null) as IList;
            if (_fieldTable != null)
                return _fieldTable.GetValue(fa) as IList;
            return null;
        }

        private void SetTable(object fa, IList table)
        {
            if (_propTable != null && _propTable.CanWrite)
                _propTable.SetValue(fa, table, null);
            else if (_fieldTable != null)
                _fieldTable.SetValue(fa, table);
        }

        private bool ContainsFallback(IList list)
        {
            for (int i = 0; i < list.Count; i++)
            {
                if (ReferenceEquals(list[i], _fallback))
                    return true;
            }
            return false;
        }

        private void PatchAll()
        {
            if (_tmpFontType == null || _fallback == null)
                return;
            bool addedAny = false;
            var all = Resources.FindObjectsOfTypeAll(_tmpFontType);
            for (int i = 0; i < all.Length; i++)
            {
                var fa = all[i];
                if (fa == null || ReferenceEquals(fa, _fallback))
                    continue;
                var table = GetTable(fa);
                if (table == null)
                {
                    var listType = typeof(List<>).MakeGenericType(_tmpFontType);
                    table = Activator.CreateInstance(listType) as IList;
                    SetTable(fa, table);
                }
                if (table == null || ContainsFallback(table))
                    continue;
                table.Add(_fallback);
                addedAny = true;
                var fm = _propMaterial != null ? _propMaterial.GetValue(fa, null) as Material : null;
                Logger.LogInfo(string.Format("fallback added to {0} (shader={1})",
                    fa.name, (fm != null && fm.shader != null) ? fm.shader.name : "null"));
                if (fa.name.Contains("NotoSansJP") && fm != null && fm.shader != null)
                    SyncMaterialFromDonor(fm);
            }

            if (addedAny)
            {
                RefreshAllTmpTexts();
                LogSubMeshStatus();
            }

            if (_global || _propGlobalFallbacks == null)
                return;
            try
            {
                var g = _propGlobalFallbacks.GetValue(null, null) as IList;
                if (g != null)
                {
                    if (!ContainsFallback(g))
                        g.Add(_fallback);
                    _global = true;
                    Logger.LogInfo("fallback added to TMP_Settings");
                }
            }
            catch (Exception) { }
        }

        private void RefreshAllTmpTexts()
        {
            if (_tmpTextType == null)
                return;
            try
            {
                var m = _tmpTextType.GetMethod("ForceMeshUpdate",
                    BindingFlags.Public | BindingFlags.Instance, null,
                    new[] { typeof(bool), typeof(bool) }, null)
                    ?? _tmpTextType.GetMethod("ForceMeshUpdate",
                    BindingFlags.Public | BindingFlags.Instance, null,
                    Type.EmptyTypes, null);
                if (m == null)
                    return;
                var args = m.GetParameters().Length == 2 ? new object[] { true, true } : null;
                var texts = Resources.FindObjectsOfTypeAll(_tmpTextType);
                for (int i = 0; i < texts.Length; i++)
                {
                    if (texts[i] != null)
                        m.Invoke(texts[i], args);
                }
            }
            catch (Exception) { }
        }

        private void PatchTextCore()
        {
            if (_tcFontType == null || _tcDone)
                return;
            var all = Resources.FindObjectsOfTypeAll(_tcFontType);
            if (all == null || all.Length == 0)
                return;
            if (_tcFallback == null)
            {
                _tcFallback = CreateTextCoreFallback();
                if (_tcFallback == null)
                {
                    _tcDone = true;
                    return;
                }
            }
            for (int i = 0; i < all.Length; i++)
            {
                var fa = all[i];
                if (fa == null || ReferenceEquals(fa, _tcFallback))
                    continue;
                var table = (_tcPropTable != null ? _tcPropTable.GetValue(fa, null)
                             : _tcFieldTable != null ? _tcFieldTable.GetValue(fa) : null) as IList;
                if (table == null)
                {
                    var listType = typeof(List<>).MakeGenericType(_tcFontType);
                    table = Activator.CreateInstance(listType) as IList;
                    if (_tcPropTable != null && _tcPropTable.CanWrite)
                        _tcPropTable.SetValue(fa, table, null);
                    else if (_tcFieldTable != null)
                        _tcFieldTable.SetValue(fa, table);
                }
                if (table == null)
                    continue;
                bool has = false;
                for (int j = 0; j < table.Count; j++)
                    if (ReferenceEquals(table[j], _tcFallback)) { has = true; break; }
                if (!has)
                {
                    table.Add(_tcFallback);
                    Logger.LogInfo("TextCore fallback added to " + fa.name);
                }
            }
        }

        private UnityEngine.Object CreateTextCoreFallback()
        {
            if (_glyphRenderModeType == null)
                return null;
            var paths = new List<string>();
            if (!string.IsNullOrEmpty(_fontFile.Value))
                paths.Add(_fontFile.Value.Trim());
            if (!string.IsNullOrEmpty(_fallbackFiles.Value))
                foreach (var p in _fallbackFiles.Value.Split(';'))
                    if (!string.IsNullOrEmpty(p.Trim())) paths.Add(p.Trim());

            try
            {
                var m = _tcFontType.GetMethod("CreateFontAsset",
                    BindingFlags.Public | BindingFlags.Static, null,
                    new[] { typeof(string), typeof(int), typeof(int), typeof(int),
                            _glyphRenderModeType, typeof(int), typeof(int) }, null);
                if (m != null)
                {
                    object sdfaa;
                    try { sdfaa = Enum.Parse(_glyphRenderModeType, "SDFAA"); }
                    catch (Exception) { sdfaa = Enum.ToObject(_glyphRenderModeType, 4165); }
                    foreach (var p in paths)
                    {
                        if (!File.Exists(p)) continue;
                        var fa = m.Invoke(null, new object[] { p, 0, 90, 9, sdfaa, 2048, 2048 }) as UnityEngine.Object;
                        if (fa != null)
                        {
                            fa.name = "RPGT TextCore fallback " + _family.Value;
                            fa.hideFlags = HideFlags.HideAndDontSave;
                            if (_tcPropMultiAtlas != null && _tcPropMultiAtlas.CanWrite)
                                _tcPropMultiAtlas.SetValue(fa, true, null);
                            Logger.LogInfo("TextCore fallback created: " + fa.name);
                            return fa;
                        }
                    }
                }
            }
            catch (Exception e)
            {
                Logger.LogWarning("TextCore fallback failed: " + InnerMessage(e));
            }
            return null;
        }

        private static string InnerMessage(Exception e)
        {
            return e.InnerException != null ? e.InnerException.Message : e.Message;
        }
    }
}
