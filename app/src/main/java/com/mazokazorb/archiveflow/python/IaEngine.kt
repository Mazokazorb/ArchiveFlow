package com.mazokazorb.archiveflow.python

import android.content.Context
import com.chaquo.python.Python
import com.mazokazorb.archiveflow.data.AccountState
import com.mazokazorb.archiveflow.data.ArchiveItemFilesResult
import com.mazokazorb.archiveflow.data.ArchiveItemSummary
import com.mazokazorb.archiveflow.data.ArchiveRemoteFile
import com.mazokazorb.archiveflow.data.ArchiveUserList
import com.mazokazorb.archiveflow.data.EditableItemMetadata
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

class IaEngine(context: Context) {

    private val configPath: String = File(context.filesDir, "ia.ini").absolutePath
    private val module get() = Python.getInstance().getModule("ia_bridge")

    interface ProgressListener {
        fun onProgress(jsonPayload: String)
    }

    interface DownloadListener {
        fun onProgress(jsonPayload: String)
        fun onFileDownloaded(localPath: String, remoteName: String)
    }

    suspend fun checkSession(): AccountState = withContext(Dispatchers.IO) {
        val raw = module.callAttr("check_session", configPath).toString()
        val obj = JSONObject(raw)
        AccountState(
            authenticated = obj.optBoolean("authenticated", false),
            email = obj.optString("email", ""),
            accessKeyPreview = obj.optString("access_key_preview", "")
        )
    }

    suspend fun loginWithCredentials(email: String, password: String): Result<AccountState> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("login_with_credentials", configPath, email, password).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                Result.success(
                    AccountState(
                        authenticated = true,
                        email = obj.optString("email", email),
                        accessKeyPreview = obj.optString("access_key_preview", "")
                    )
                )
            } else {
                Result.failure(Exception(obj.optString("error", "Erro ao autenticar.")))
            }
        }

    suspend fun loginWithS3Keys(
        accessKey: String,
        secretKey: String,
        email: String = ""
    ): Result<AccountState> = withContext(Dispatchers.IO) {
        val raw = module.callAttr("login_with_s3_keys", configPath, accessKey, secretKey, email).toString()
        val obj = JSONObject(raw)
        if (obj.optBoolean("ok", false)) {
            Result.success(
                AccountState(
                    authenticated = true,
                    email = obj.optString("email", email.ifBlank { "Conta S3" }),
                    accessKeyPreview = obj.optString("access_key_preview", "")
                )
            )
        } else {
            Result.failure(Exception(obj.optString("error", "Chaves S3 inválidas.")))
        }
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        module.callAttr("logout", configPath)
    }

    suspend fun checkIdentifierAvailable(identifier: String): Result<Boolean> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("check_identifier_available", configPath, identifier).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                Result.success(!obj.optBoolean("exists", false))
            } else {
                Result.failure(Exception(obj.optString("error", "Erro ao verificar identificador")))
            }
        }

    suspend fun deleteItem(identifier: String): Result<Int> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("delete_item", configPath, identifier).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                Result.success(obj.optInt("deleted_files", 0))
            } else {
                Result.failure(Exception(obj.optString("error", "Não foi possível excluir o item.")))
            }
        }

    suspend fun listItemFiles(identifierOrUrl: String): Result<ArchiveItemFilesResult> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("list_item_files", configPath, identifierOrUrl).toString()
            val obj = JSONObject(raw)
            if (!obj.optBoolean("ok", false)) {
                return@withContext Result.failure(Exception(obj.optString("error", "Não foi possível listar arquivos.")))
            }
            val arr = obj.getJSONArray("files")
            val files = mutableListOf<ArchiveRemoteFile>()
            for (i in 0 until arr.length()) {
                val f = arr.getJSONObject(i)
                files.add(
                    ArchiveRemoteFile(
                        name = f.getString("name"),
                        sizeBytes = f.optLong("size", 0L),
                        format = f.optString("format", ""),
                        source = f.optString("source", "")
                    )
                )
            }
            Result.success(
                ArchiveItemFilesResult(
                    identifier = obj.getString("identifier"),
                    title = obj.optString("title", obj.getString("identifier")),
                    files = files
                )
            )
        }

    fun uploadItemBlocking(
        jobId: String,
        identifier: String,
        filesJson: String,
        metadataJson: String,
        queueDerive: Boolean,
        listener: ProgressListener
    ): String {
        return module.callAttr(
            "upload_item",
            configPath,
            jobId,
            identifier,
            filesJson,
            metadataJson,
            queueDerive,
            listener
        ).toString()
    }

    fun resumeUploadBlocking(
        jobId: String,
        listener: ProgressListener
    ): String {
        return module.callAttr(
            "resume_upload",
            configPath,
            jobId,
            listener
        ).toString()
    }

    fun downloadItemFilesBlocking(
        jobId: String,
        identifier: String,
        filesJson: String,
        stagingDir: String,
        listener: DownloadListener
    ): String {
        return module.callAttr(
            "download_item_files",
            configPath,
            jobId,
            identifier,
            filesJson,
            stagingDir,
            listener
        ).toString()
    }

    fun cancelJob(jobId: String) {
        module.callAttr("cancel_job", jobId)
    }

    fun pauseJob(jobId: String) {
        module.callAttr("pause_job", jobId)
    }

    fun listPendingResumableJobs(): List<String> {
        return runCatching {
            val raw = module.callAttr("list_pending_resumable_jobs", configPath).toString()
            val arr = JSONObject(raw).optJSONArray("jobs") ?: return emptyList()
            (0 until arr.length()).map { arr.getString(it) }
        }.getOrDefault(emptyList())
    }

    suspend fun fetchUserItems(emailOrQuery: String): Result<List<ArchiveItemSummary>> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("fetch_user_items", configPath, emailOrQuery).toString()
            val obj = JSONObject(raw)
            if (!obj.optBoolean("ok", false)) {
                return@withContext Result.failure(Exception(obj.optString("error", "Falha na busca.")))
            }
            val arr = obj.getJSONArray("items")
            val items = mutableListOf<ArchiveItemSummary>()
            for (i in 0 until arr.length()) {
                val r = arr.getJSONObject(i)
                items.add(
                    ArchiveItemSummary(
                        identifier = r.getString("identifier"),
                        title = r.optString("title", r.getString("identifier")),
                        mediatype = r.optString("mediatype", "data"),
                        downloads = r.optInt("downloads", 0),
                        itemSizeBytes = r.optLong("item_size", 0L),
                        publicDate = r.optString("publicdate", "")
                    )
                )
            }
            Result.success(items)
        }

    suspend fun fetchUserFavoritesAndLists(): Result<Pair<List<ArchiveItemSummary>, List<ArchiveUserList>>> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("fetch_user_favorites_and_lists", configPath).toString()
            val obj = JSONObject(raw)
            if (!obj.optBoolean("ok", false)) {
                return@withContext Result.failure(Exception(obj.optString("error", "Falha ao carregar favoritos.")))
            }
            val favArr = obj.getJSONArray("favorites")
            val favs = mutableListOf<ArchiveItemSummary>()
            for (i in 0 until favArr.length()) {
                val r = favArr.getJSONObject(i)
                favs.add(
                    ArchiveItemSummary(
                        identifier = r.getString("identifier"),
                        title = r.optString("title", r.getString("identifier")),
                        mediatype = r.optString("mediatype", "data"),
                        downloads = r.optInt("downloads", 0),
                        itemSizeBytes = r.optLong("item_size", 0L),
                        publicDate = r.optString("publicdate", "")
                    )
                )
            }
            val listArr = obj.getJSONArray("lists")
            val lists = mutableListOf<ArchiveUserList>()
            for (i in 0 until listArr.length()) {
                val l = listArr.getJSONObject(i)
                lists.add(
                    ArchiveUserList(
                        listId = l.optString("list_id", ""),
                        name = l.optString("name", "Lista"),
                        count = l.optInt("count", 0)
                    )
                )
            }
            Result.success(favs to lists)
        }

    suspend fun getItemMetadata(identifier: String): Result<EditableItemMetadata> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("get_item_metadata", configPath, identifier).toString()
            val obj = JSONObject(raw)
            if (!obj.optBoolean("ok", false)) {
                return@withContext Result.failure(Exception(obj.optString("error", "Falha ao ler metadados.")))
            }
            Result.success(
                EditableItemMetadata(
                    identifier = obj.getString("identifier"),
                    title = obj.optString("title", ""),
                    description = obj.optString("description", ""),
                    collection = obj.optString("collection", ""),
                    subjects = obj.optString("subjects", ""),
                    creator = obj.optString("creator", ""),
                    licenseUrl = obj.optString("licenseurl", "")
                )
            )
        }

    suspend fun updateItemMetadata(metadata: EditableItemMetadata): Result<Unit> =
        withContext(Dispatchers.IO) {
            val json = JSONObject().apply {
                put("title", metadata.title)
                put("description", metadata.description)
                put("collection", metadata.collection)
                put("subjects", metadata.subjects)
                put("creator", metadata.creator)
                put("licenseurl", metadata.licenseUrl)
            }.toString()
            val raw = module.callAttr("update_item_metadata", configPath, metadata.identifier, json).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                Result.success(Unit)
            } else {
                Result.failure(Exception(obj.optString("error", "Falha ao atualizar metadados.")))
            }
        }

    suspend fun deleteItemFile(identifier: String, remoteName: String): Result<Unit> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("delete_item_file", configPath, identifier, remoteName).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                Result.success(Unit)
            } else {
                Result.failure(Exception(obj.optString("error", "Falha ao excluir arquivo.")))
            }
        }

    suspend fun fetchListItems(listId: String): Result<List<ArchiveItemSummary>> =
        withContext(Dispatchers.IO) {
            val raw = module.callAttr("fetch_list_items", configPath, listId).toString()
            val obj = JSONObject(raw)
            if (!obj.optBoolean("ok", false)) {
                return@withContext Result.failure(Exception(obj.optString("error", "Falha ao carregar lista.")))
            }
            val arr = obj.getJSONArray("items")
            val items = mutableListOf<ArchiveItemSummary>()
            for (i in 0 until arr.length()) {
                val r = arr.getJSONObject(i)
                items.add(
                    ArchiveItemSummary(
                        identifier = r.getString("identifier"),
                        title = r.optString("title", r.getString("identifier")),
                        mediatype = r.optString("mediatype", "data"),
                        downloads = r.optInt("downloads", 0),
                        itemSizeBytes = r.optLong("item_size", 0L),
                        publicDate = r.optString("publicdate", "")
                    )
                )
            }
            Result.success(items)
        }
}
