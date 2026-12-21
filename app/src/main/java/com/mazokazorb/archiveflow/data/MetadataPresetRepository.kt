package com.mazokazorb.archiveflow.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

class MetadataPresetRepository(context: Context) {

    private val prefs = context.getSharedPreferences("archiveflow_presets", Context.MODE_PRIVATE)

    fun loadPresets(): List<MetadataPreset> {
        val raw = prefs.getString("presets_json", "[]") ?: "[]"
        val arr = JSONArray(raw)
        val out = mutableListOf<MetadataPreset>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            out.add(
                MetadataPreset(
                    id = o.getString("id"),
                    name = o.getString("name"),
                    mediatype = o.optString("mediatype", "opensource"),
                    collection = o.optString("collection", "opensource"),
                    subjects = o.optString("subjects", ""),
                    creator = o.optString("creator", ""),
                    licenseUrl = o.optString("licenseUrl", ""),
                    queueDerive = o.optBoolean("queueDerive", true)
                )
            )
        }
        return out
    }

    fun savePreset(preset: MetadataPreset) {
        val current = loadPresets().filterNot { it.id == preset.id }.toMutableList()
        current.add(0, preset)
        persist(current.take(20))
    }

    fun deletePreset(presetId: String) {
        persist(loadPresets().filterNot { it.id == presetId })
    }

    private fun persist(list: List<MetadataPreset>) {
        val arr = JSONArray()
        list.forEach { p ->
            arr.put(JSONObject().apply {
                put("id", p.id)
                put("name", p.name)
                put("mediatype", p.mediatype)
                put("collection", p.collection)
                put("subjects", p.subjects)
                put("creator", p.creator)
                put("licenseUrl", p.licenseUrl)
                put("queueDerive", p.queueDerive)
            })
        }
        prefs.edit().putString("presets_json", arr.toString()).apply()
    }
}
