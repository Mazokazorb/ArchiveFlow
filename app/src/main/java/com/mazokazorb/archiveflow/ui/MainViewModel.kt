package com.mazokazorb.archiveflow.ui

import android.app.Application
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.mazokazorb.archiveflow.data.*
import com.mazokazorb.archiveflow.python.IaEngine
import com.mazokazorb.archiveflow.service.ArchiveWorkerService
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

class MainViewModel(application: Application) : AndroidViewModel(application) {

    private val engine = IaEngine(application)
    private val presetRepo = MetadataPresetRepository(application)
    private val appPrefs = application.getSharedPreferences("archiveflow_prefs", android.content.Context.MODE_PRIVATE)

    private val _themeMode = MutableStateFlow(
        runCatching {
            AppThemeMode.valueOf(appPrefs.getString("theme_mode", AppThemeMode.DARK.name) ?: AppThemeMode.DARK.name)
        }.getOrDefault(AppThemeMode.DARK)
    )
    val themeMode: StateFlow<AppThemeMode> = _themeMode.asStateFlow()

    fun setThemeMode(mode: AppThemeMode) {
        _themeMode.value = mode
        appPrefs.edit().putString("theme_mode", mode.name).apply()
    }

    private val _account = MutableStateFlow(AccountState())
    val account: StateFlow<AccountState> = _account.asStateFlow()

    private val _isCheckingSession = MutableStateFlow(true)
    val isCheckingSession: StateFlow<Boolean> = _isCheckingSession.asStateFlow()

    private val _loginLoading = MutableStateFlow(false)
    val loginLoading: StateFlow<Boolean> = _loginLoading.asStateFlow()

    private val _loginError = MutableStateFlow<String?>(null)
    val loginError: StateFlow<String?> = _loginError.asStateFlow()

    private val _pickedFiles = MutableStateFlow<List<PickedFile>>(emptyList())
    val pickedFiles: StateFlow<List<PickedFile>> = _pickedFiles.asStateFlow()

    private val _identifierAvailable = MutableStateFlow<Boolean?>(null)
    val identifierAvailable: StateFlow<Boolean?> = _identifierAvailable.asStateFlow()

    private val _checkingIdentifier = MutableStateFlow(false)
    val checkingIdentifier: StateFlow<Boolean> = _checkingIdentifier.asStateFlow()

    private val _userItems = MutableStateFlow<List<ArchiveItemSummary>>(emptyList())
    val userItems: StateFlow<List<ArchiveItemSummary>> = _userItems.asStateFlow()

    private val _userFavorites = MutableStateFlow<List<ArchiveItemSummary>>(emptyList())
    val userFavorites: StateFlow<List<ArchiveItemSummary>> = _userFavorites.asStateFlow()

    private val _userLists = MutableStateFlow<List<ArchiveUserList>>(emptyList())
    val userLists: StateFlow<List<ArchiveUserList>> = _userLists.asStateFlow()

    private val _itemsLoading = MutableStateFlow(false)
    val itemsLoading: StateFlow<Boolean> = _itemsLoading.asStateFlow()

    private val _itemsError = MutableStateFlow<String?>(null)
    val itemsError: StateFlow<String?> = _itemsError.asStateFlow()

    private val _actionMessage = MutableStateFlow<String?>(null)
    val actionMessage: StateFlow<String?> = _actionMessage.asStateFlow()

    private val _preselectedExistingId = MutableStateFlow<String?>(null)
    val preselectedExistingId: StateFlow<String?> = _preselectedExistingId.asStateFlow()

    private val _presets = MutableStateFlow<List<MetadataPreset>>(emptyList())
    val presets: StateFlow<List<MetadataPreset>> = _presets.asStateFlow()

    private val _existingRemoteFiles = MutableStateFlow<Set<String>>(emptySet())
    val existingRemoteFiles: StateFlow<Set<String>> = _existingRemoteFiles.asStateFlow()

    private val _editingMetadata = MutableStateFlow<EditableItemMetadata?>(null)
    val editingMetadata: StateFlow<EditableItemMetadata?> = _editingMetadata.asStateFlow()

    private val _editingMetadataLoading = MutableStateFlow(false)
    val editingMetadataLoading: StateFlow<Boolean> = _editingMetadataLoading.asStateFlow()

    private val _selectedListTitle = MutableStateFlow<String?>(null)
    val selectedListTitle: StateFlow<String?> = _selectedListTitle.asStateFlow()

    private val _selectedListItems = MutableStateFlow<List<ArchiveItemSummary>>(emptyList())
    val selectedListItems: StateFlow<List<ArchiveItemSummary>> = _selectedListItems.asStateFlow()

    private val _listItemsLoading = MutableStateFlow(false)
    val listItemsLoading: StateFlow<Boolean> = _listItemsLoading.asStateFlow()

    // Download state
    private val _downloadInput = MutableStateFlow("")
    val downloadInput: StateFlow<String> = _downloadInput.asStateFlow()

    private val _downloadItemResult = MutableStateFlow<ArchiveItemFilesResult?>(null)
    val downloadItemResult: StateFlow<ArchiveItemFilesResult?> = _downloadItemResult.asStateFlow()

    private val _downloadLookupLoading = MutableStateFlow(false)
    val downloadLookupLoading: StateFlow<Boolean> = _downloadLookupLoading.asStateFlow()

    private val _downloadLookupError = MutableStateFlow<String?>(null)
    val downloadLookupError: StateFlow<String?> = _downloadLookupError.asStateFlow()

    val activeJobs = ArchiveWorkerService.activeJobs
    val historyJobs = ArchiveWorkerService.historyJobs

    init {
        ArchiveWorkerService.refreshHistory(application)
        _presets.value = presetRepo.loadPresets()
        viewModelScope.launch {
            _account.value = engine.checkSession()
            _isCheckingSession.value = false
            if (_account.value.authenticated) {
                loadUserItems(_account.value.email)
                loadFavoritesAndLists()
                engine.listPendingResumableJobs().forEach { pendingId ->
                    ArchiveWorkerService.enqueueResumeUpload(getApplication(), pendingId)
                }
            }
        }
    }

    fun clearActionMessage() {
        _actionMessage.value = null
    }

    fun selectExistingItemForUpload(identifier: String) {
        _preselectedExistingId.value = identifier
    }

    fun consumePreselectedExistingId() {
        _preselectedExistingId.value = null
    }

    fun openItemForDownload(identifierOrUrl: String) {
        _downloadInput.value = identifierOrUrl
        lookupDownloadItem(identifierOrUrl)
    }

    fun updateDownloadInput(value: String) {
        _downloadInput.value = value
    }

    fun clearDownloadSelection() {
        _downloadInput.value = ""
        _downloadItemResult.value = null
        _downloadLookupError.value = null
    }

    fun lookupDownloadItem(identifierOrUrl: String) {
        if (identifierOrUrl.isBlank()) return
        viewModelScope.launch {
            _downloadLookupLoading.value = true
            _downloadLookupError.value = null
            engine.listItemFiles(identifierOrUrl)
                .onSuccess { _downloadItemResult.value = it }
                .onFailure {
                    _downloadItemResult.value = null
                    _downloadLookupError.value = it.message ?: "Erro ao buscar arquivos."
                }
            _downloadLookupLoading.value = false
        }
    }

    fun startDownload(identifier: String, title: String, files: List<ArchiveRemoteFile>, skipExisting: Boolean = true) {
        if (files.isEmpty()) return
        ArchiveWorkerService.enqueueDownload(
            context = getApplication(),
            identifier = identifier,
            title = title,
            files = files,
            skipExisting = skipExisting
        )
    }

    fun deleteRemoteFile(identifier: String, remoteName: String) {
        viewModelScope.launch {
            engine.deleteItemFile(identifier, remoteName)
                .onSuccess {
                    _downloadItemResult.value = _downloadItemResult.value?.let { cur ->
                        if (cur.identifier == identifier) {
                            cur.copy(files = cur.files.filterNot { it.name == remoteName })
                        } else cur
                    }
                    _actionMessage.value = "Arquivo '$remoteName' excluído de $identifier."
                }
                .onFailure { err ->
                    _actionMessage.value = "Erro ao excluir arquivo: ${err.message}"
                }
        }
    }

    fun openMetadataEditor(identifier: String) {
        viewModelScope.launch {
            _editingMetadataLoading.value = true
            engine.getItemMetadata(identifier)
                .onSuccess { _editingMetadata.value = it }
                .onFailure { err -> _actionMessage.value = "Erro ao ler metadados: ${err.message}" }
            _editingMetadataLoading.value = false
        }
    }

    fun dismissMetadataEditor() {
        _editingMetadata.value = null
    }

    fun saveEditedMetadata(metadata: EditableItemMetadata) {
        viewModelScope.launch {
            _editingMetadataLoading.value = true
            engine.updateItemMetadata(metadata)
                .onSuccess {
                    _editingMetadata.value = null
                    _userItems.value = _userItems.value.map {
                        if (it.identifier == metadata.identifier && metadata.title.isNotBlank()) {
                            it.copy(title = metadata.title)
                        } else it
                    }
                    _actionMessage.value = "Metadados de ${metadata.identifier} atualizados!"
                }
                .onFailure { err -> _actionMessage.value = "Erro ao salvar metadados: ${err.message}" }
            _editingMetadataLoading.value = false
        }
    }

    fun openUserList(list: ArchiveUserList) {
        _selectedListTitle.value = list.name
        _selectedListItems.value = emptyList()
        viewModelScope.launch {
            _listItemsLoading.value = true
            engine.fetchListItems(list.listId)
                .onSuccess { _selectedListItems.value = it }
                .onFailure { err -> _actionMessage.value = "Erro ao carregar lista: ${err.message}" }
            _listItemsLoading.value = false
        }
    }

    fun dismissUserList() {
        _selectedListTitle.value = null
        _selectedListItems.value = emptyList()
    }

    fun saveMetadataPreset(preset: MetadataPreset) {
        presetRepo.savePreset(preset)
        _presets.value = presetRepo.loadPresets()
    }

    fun deleteMetadataPreset(presetId: String) {
        presetRepo.deletePreset(presetId)
        _presets.value = presetRepo.loadPresets()
    }

    fun renamePickedFile(uri: Uri, newRemoteName: String) {
        val cleaned = newRemoteName.trim().trimStart('/')
        if (cleaned.isBlank()) return
        _pickedFiles.value = _pickedFiles.value.map {
            if (it.uri == uri) it.copy(remoteName = cleaned) else it
        }
    }

    fun deleteItem(identifier: String) {
        viewModelScope.launch {
            _itemsLoading.value = true
            engine.deleteItem(identifier)
                .onSuccess { count ->
                    _userItems.value = _userItems.value.filterNot { it.identifier == identifier }
                    _userFavorites.value = _userFavorites.value.filterNot { it.identifier == identifier }
                    _actionMessage.value = "$count arquivo(s) removido(s) de $identifier."
                }
                .onFailure { err ->
                    _actionMessage.value = "Erro ao excluir: ${err.message}"
                }
            _itemsLoading.value = false
        }
    }

    fun loadFavoritesAndLists() {
        viewModelScope.launch {
            engine.fetchUserFavoritesAndLists()
                .onSuccess { (favs, lists) ->
                    _userFavorites.value = favs
                    _userLists.value = lists
                }
        }
    }

    fun loginWithEmail(email: String, password: String) {
        viewModelScope.launch {
            _loginLoading.value = true
            _loginError.value = null
            engine.loginWithCredentials(email, password)
                .onSuccess { state ->
                    _account.value = state
                    loadUserItems(state.email)
                    loadFavoritesAndLists()
                }
                .onFailure { err ->
                    _loginError.value = err.message ?: "Não foi possível entrar."
                }
            _loginLoading.value = false
        }
    }

    fun loginWithS3(accessKey: String, secretKey: String, email: String) {
        viewModelScope.launch {
            _loginLoading.value = true
            _loginError.value = null
            engine.loginWithS3Keys(accessKey, secretKey, email)
                .onSuccess { state ->
                    _account.value = state
                    loadUserItems(state.email)
                    loadFavoritesAndLists()
                }
                .onFailure { err ->
                    _loginError.value = err.message ?: "Chaves inválidas."
                }
            _loginLoading.value = false
        }
    }

    fun logout() {
        viewModelScope.launch {
            engine.logout()
            _account.value = AccountState(authenticated = false)
            _userItems.value = emptyList()
            _userFavorites.value = emptyList()
            _userLists.value = emptyList()
            _downloadItemResult.value = null
        }
    }

    fun addPickedUris(uris: List<Uri>) {
        val resolver = getApplication<Application>().contentResolver
        val newItems = uris.mapNotNull { uri ->
            var name = "arquivo"
            var size = 0L
            resolver.query(uri, null, null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (nameIdx >= 0) name = cursor.getString(nameIdx) ?: "arquivo"
                    if (sizeIdx >= 0) size = cursor.getLong(sizeIdx)
                }
            }
            PickedFile(uri = uri, displayName = name, sizeBytes = size)
        }
        val existingUris = _pickedFiles.value.map { it.uri }.toSet()
        _pickedFiles.value = _pickedFiles.value + newItems.filterNot { it.uri in existingUris }
    }

    fun removePickedFile(uri: Uri) {
        _pickedFiles.value = _pickedFiles.value.filterNot { it.uri == uri }
    }

    fun checkIdentifier(identifier: String) {
        if (identifier.isBlank()) {
            _identifierAvailable.value = null
            _existingRemoteFiles.value = emptySet()
            return
        }
        viewModelScope.launch {
            _checkingIdentifier.value = true
            engine.checkIdentifierAvailable(identifier)
                .onSuccess { available ->
                    _identifierAvailable.value = available
                    if (!available) {
                        engine.listItemFiles(identifier).onSuccess { res ->
                            _existingRemoteFiles.value = res.files.map { it.name }.toSet()
                        }
                    } else {
                        _existingRemoteFiles.value = emptySet()
                    }
                }
                .onFailure {
                    _identifierAvailable.value = null
                    _existingRemoteFiles.value = emptySet()
                }
            _checkingIdentifier.value = false
        }
    }

    fun resetIdentifierAvailability() {
        _identifierAvailable.value = null
        _existingRemoteFiles.value = emptySet()
    }

    fun startUpload(metadata: UploadMetadata) {
        val files = _pickedFiles.value
        if (files.isEmpty()) return
        ArchiveWorkerService.enqueueUpload(
            context = getApplication(),
            uris = files.map { it.uri },
            names = files.map { it.remoteName.ifBlank { it.displayName } },
            metadata = metadata
        )
        _pickedFiles.value = emptyList()
        _identifierAvailable.value = null
    }

    fun cancelJob(jobId: String) {
        ArchiveWorkerService.cancelJob(getApplication(), jobId)
    }

    fun pauseJob(jobId: String) {
        ArchiveWorkerService.pauseJob(getApplication(), jobId)
    }

    fun resumeJob(jobId: String) {
        ArchiveWorkerService.enqueueResumeUpload(getApplication(), jobId)
    }

    fun deleteHistoryJob(jobId: String) {
        ArchiveWorkerService.deleteHistoryJob(getApplication(), jobId)
    }

    fun clearHistory() {
        ArchiveWorkerService.clearHistory(getApplication())
    }

    fun refreshAccountData(currentQuery: String) {
        val effectiveQuery = currentQuery.ifBlank { _account.value.email }
        loadUserItems(effectiveQuery)
        loadFavoritesAndLists()
    }

    fun loadUserItems(query: String) {
        viewModelScope.launch {
            _itemsLoading.value = true
            _itemsError.value = null
            engine.fetchUserItems(query)
                .onSuccess { _userItems.value = it }
                .onFailure { _itemsError.value = it.message }
            _itemsLoading.value = false
        }
    }
}
