package com.mazokazorb.archiveflow

import android.Manifest
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Analytics
import androidx.compose.material.icons.rounded.CloudDownload
import androidx.compose.material.icons.rounded.CloudUpload
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.mazokazorb.archiveflow.ui.MainViewModel
import com.mazokazorb.archiveflow.ui.screens.AccountScreen
import com.mazokazorb.archiveflow.ui.screens.DownloadScreen
import com.mazokazorb.archiveflow.ui.screens.LoginScreen
import com.mazokazorb.archiveflow.ui.screens.MetricsScreen
import com.mazokazorb.archiveflow.ui.screens.UploadScreen
import com.mazokazorb.archiveflow.ui.theme.ArchiveFlowTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            ArchiveFlowTheme {
                ArchiveFlowRoot()
            }
        }
    }
}

@Composable
private fun ArchiveFlowRoot(vm: MainViewModel = viewModel()) {
    val account by vm.account.collectAsStateWithLifecycle()
    val checkingSession by vm.isCheckingSession.collectAsStateWithLifecycle()
    val loginLoading by vm.loginLoading.collectAsStateWithLifecycle()
    val loginError by vm.loginError.collectAsStateWithLifecycle()

    val pickedFiles by vm.pickedFiles.collectAsStateWithLifecycle()
    val identifierAvailable by vm.identifierAvailable.collectAsStateWithLifecycle()
    val checkingIdentifier by vm.checkingIdentifier.collectAsStateWithLifecycle()
    val activeJobs by vm.activeJobs.collectAsStateWithLifecycle()
    val historyJobs by vm.historyJobs.collectAsStateWithLifecycle()
    val userItems by vm.userItems.collectAsStateWithLifecycle()
    val userFavorites by vm.userFavorites.collectAsStateWithLifecycle()
    val userLists by vm.userLists.collectAsStateWithLifecycle()
    val itemsLoading by vm.itemsLoading.collectAsStateWithLifecycle()
    val itemsError by vm.itemsError.collectAsStateWithLifecycle()
    val actionMessage by vm.actionMessage.collectAsStateWithLifecycle()
    val preselectedExistingId by vm.preselectedExistingId.collectAsStateWithLifecycle()

    val downloadInput by vm.downloadInput.collectAsStateWithLifecycle()
    val downloadItemResult by vm.downloadItemResult.collectAsStateWithLifecycle()
    val downloadLookupLoading by vm.downloadLookupLoading.collectAsStateWithLifecycle()
    val downloadLookupError by vm.downloadLookupError.collectAsStateWithLifecycle()

    var selectedTab by remember { mutableIntStateOf(0) }

    val notificationPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) {}

    LaunchedEffect(account.authenticated) {
        if (account.authenticated && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    if (checkingSession) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator()
        }
        return
    }

    if (!account.authenticated) {
        LoginScreen(
            isLoading = loginLoading,
            errorMessage = loginError,
            onLoginEmail = vm::loginWithEmail,
            onLoginS3 = vm::loginWithS3
        )
        return
    }

    Scaffold(
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = selectedTab == 0,
                    onClick = { selectedTab = 0 },
                    icon = { Icon(Icons.Rounded.CloudUpload, contentDescription = null) },
                    label = { Text("Upload") }
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = { selectedTab = 1 },
                    icon = { Icon(Icons.Rounded.CloudDownload, contentDescription = null) },
                    label = { Text("Baixar") }
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = { selectedTab = 2 },
                    icon = {
                        BadgedBox(
                            badge = {
                                if (activeJobs.isNotEmpty()) {
                                    Badge { Text("${activeJobs.size}") }
                                }
                            }
                        ) {
                            Icon(Icons.Rounded.Analytics, contentDescription = null)
                        }
                    },
                    label = { Text("Métricas") }
                )
                NavigationBarItem(
                    selected = selectedTab == 3,
                    onClick = { selectedTab = 3 },
                    icon = { Icon(Icons.Rounded.Person, contentDescription = null) },
                    label = { Text("Conta") }
                )
            }
        }
    ) { innerPadding ->
        Box(modifier = Modifier.padding(innerPadding)) {
            when (selectedTab) {
                0 -> UploadScreen(
                    pickedFiles = pickedFiles,
                    userItems = userItems,
                    itemsLoading = itemsLoading,
                    userEmail = account.email,
                    preselectedExistingId = preselectedExistingId,
                    identifierAvailable = identifierAvailable,
                    checkingIdentifier = checkingIdentifier,
                    onConsumePreselected = vm::consumePreselectedExistingId,
                    onRefreshUserItems = vm::loadUserItems,
                    onAddFiles = vm::addPickedUris,
                    onRemoveFile = vm::removePickedFile,
                    onCheckIdentifier = vm::checkIdentifier,
                    onIdentifierChanged = vm::resetIdentifierAvailability,
                    onStartUpload = { metadata ->
                        vm.startUpload(metadata)
                        selectedTab = 2
                    }
                )
                1 -> DownloadScreen(
                    inputValue = downloadInput,
                    userItems = userItems,
                    itemResult = downloadItemResult,
                    isLoading = downloadLookupLoading,
                    errorMessage = downloadLookupError,
                    onInputChange = vm::updateDownloadInput,
                    onLookupItem = vm::lookupDownloadItem,
                    onClearSelection = vm::clearDownloadSelection,
                    onStartDownload = { id, title, files ->
                        vm.startDownload(id, title, files)
                        selectedTab = 2
                    }
                )
                2 -> MetricsScreen(
                    activeJobs = activeJobs,
                    historyJobs = historyJobs,
                    onCancelJob = vm::cancelJob,
                    onDeleteHistoryJob = vm::deleteHistoryJob,
                    onClearHistory = vm::clearHistory
                )
                3 -> AccountScreen(
                    account = account,
                    items = userItems,
                    favorites = userFavorites,
                    userLists = userLists,
                    isLoading = itemsLoading,
                    errorMessage = itemsError,
                    actionMessage = actionMessage,
                    onClearActionMessage = vm::clearActionMessage,
                    onSearchItems = vm::loadUserItems,
                    onRefreshAccount = vm::refreshAccountData,
                    onRefreshFavorites = vm::loadFavoritesAndLists,
                    onUploadToExistingItem = { id ->
                        vm.selectExistingItemForUpload(id)
                        selectedTab = 0
                    },
                    onDownloadFromItem = { id ->
                        vm.openItemForDownload(id)
                        selectedTab = 1
                    },
                    onDeleteItem = vm::deleteItem,
                    onLogout = vm::logout
                )
            }
        }
    }
}
