package com.mazokazorb.archiveflow.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mazokazorb.archiveflow.data.AccountState
import com.mazokazorb.archiveflow.data.ArchiveItemSummary
import com.mazokazorb.archiveflow.data.ArchiveUserList
import com.mazokazorb.archiveflow.data.EditableItemMetadata
import com.mazokazorb.archiveflow.data.formatBytes

@Composable
fun AccountScreen(
    account: AccountState,
    themeMode: com.mazokazorb.archiveflow.data.AppThemeMode,
    onThemeModeChange: (com.mazokazorb.archiveflow.data.AppThemeMode) -> Unit,
    items: List<ArchiveItemSummary>,
    favorites: List<ArchiveItemSummary>,
    userLists: List<ArchiveUserList>,
    isLoading: Boolean,
    errorMessage: String?,
    actionMessage: String?,
    onClearActionMessage: () -> Unit,
    onSearchItems: (String) -> Unit,
    onRefreshAccount: (String) -> Unit,
    onRefreshFavorites: () -> Unit,
    onUploadToExistingItem: (String) -> Unit,
    onDownloadFromItem: (String) -> Unit,
    editingMetadata: EditableItemMetadata?,
    editingMetadataLoading: Boolean,
    selectedListTitle: String?,
    selectedListItems: List<ArchiveItemSummary>,
    listItemsLoading: Boolean,
    onOpenMetadataEditor: (String) -> Unit,
    onDismissMetadataEditor: () -> Unit,
    onSaveMetadata: (EditableItemMetadata) -> Unit,
    onOpenUserList: (ArchiveUserList) -> Unit,
    onDismissUserList: () -> Unit,
    onDeleteItem: (String) -> Unit,
    onLogout: () -> Unit
) {
    val context = LocalContext.current
    var query by remember { mutableStateOf(account.email.takeIf { it.contains("@") } ?: "") }
    LaunchedEffect(account.email) {
        if (query.isBlank() && account.email.contains("@")) {
            query = account.email
        }
    }
    var subTab by remember { mutableIntStateOf(0) } // 0 = Meus Itens, 1 = Favoritos, 2 = Listas
    var itemToDelete by remember { mutableStateOf<ArchiveItemSummary?>(null) }
    var showAboutDialog by remember { mutableStateOf(false) }

    val snackbarHostState = remember { SnackbarHostState() }
    LaunchedEffect(actionMessage) {
        if (!actionMessage.isNullOrBlank()) {
            snackbarHostState.showSnackbar(actionMessage)
            onClearActionMessage()
        }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbarHostState) },
        containerColor = MaterialTheme.colorScheme.background
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            contentPadding = PaddingValues(vertical = 12.dp)
        ) {
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Conta e Itens",
                        style = MaterialTheme.typography.headlineSmall,
                        fontWeight = FontWeight.Bold
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalIconButton(onClick = { showAboutDialog = true }) {
                            Icon(Icons.Rounded.Info, contentDescription = "Sobre")
                        }
                        FilledTonalIconButton(
                            onClick = { onRefreshAccount(query) },
                            enabled = !isLoading
                        ) {
                            Icon(Icons.Rounded.Refresh, contentDescription = "Atualizar conta e itens")
                        }
                    }
                }
            }

            item {
                Card(
                    shape = RoundedCornerShape(20.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier.padding(16.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Surface(
                            shape = RoundedCornerShape(14.dp),
                            color = MaterialTheme.colorScheme.primaryContainer,
                            modifier = Modifier.size(48.dp)
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Icon(
                                    Icons.Rounded.Person,
                                    contentDescription = null,
                                    tint = MaterialTheme.colorScheme.onPrimaryContainer
                                )
                            }
                        }
                        Spacer(modifier = Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = account.email.ifBlank { "Conectado" },
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = "Chave S3: ${account.accessKeyPreview} • v2.7.0",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        OutlinedButton(onClick = onLogout, shape = RoundedCornerShape(12.dp)) {
                            Text("Sair")
                        }
                    }
                }
            }

            item {
                Card(
                    shape = RoundedCornerShape(18.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            text = "Aparência",
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.SemiBold
                        )
                        SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                            listOf(
                                com.mazokazorb.archiveflow.data.AppThemeMode.DARK to "Escuro",
                                com.mazokazorb.archiveflow.data.AppThemeMode.LIGHT to "Claro",
                                com.mazokazorb.archiveflow.data.AppThemeMode.OLED to "OLED"
                            ).forEachIndexed { idx, (mode, label) ->
                                SegmentedButton(
                                    selected = themeMode == mode,
                                    onClick = { onThemeModeChange(mode) },
                                    shape = SegmentedButtonDefaults.itemShape(index = idx, count = 3)
                                ) {
                                    Text(label)
                                }
                            }
                        }
                    }
                }
            }

            item {
                SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                    SegmentedButton(
                        selected = subTab == 0,
                        onClick = { subTab = 0 },
                        shape = SegmentedButtonDefaults.itemShape(index = 0, count = 3)
                    ) {
                        Text("Meus Itens")
                    }
                    SegmentedButton(
                        selected = subTab == 1,
                        onClick = {
                            subTab = 1
                            onRefreshFavorites()
                        },
                        shape = SegmentedButtonDefaults.itemShape(index = 1, count = 3)
                    ) {
                        Text("Favoritos")
                    }
                    SegmentedButton(
                        selected = subTab == 2,
                        onClick = {
                            subTab = 2
                            onRefreshFavorites()
                        },
                        shape = SegmentedButtonDefaults.itemShape(index = 2, count = 3)
                    ) {
                        Text("Listas")
                    }
                }
            }

            if (subTab == 0) {
                item {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        OutlinedTextField(
                            value = query,
                            onValueChange = { query = it },
                            label = { Text("Buscar meus itens ou consulta") },
                            placeholder = { Text("email ou collection:...") },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier.weight(1f)
                        )
                        FilledIconButton(
                            onClick = { onSearchItems(query) },
                            enabled = query.isNotBlank() && !isLoading,
                            modifier = Modifier.size(52.dp)
                        ) {
                            Icon(Icons.Rounded.Search, contentDescription = "Buscar")
                        }
                    }
                }

                if (isLoading) {
                    item {
                        Box(modifier = Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                            CircularProgressIndicator()
                        }
                    }
                }

                if (!errorMessage.isNullOrBlank()) {
                    item {
                        Text(errorMessage, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    }
                }

                if (!isLoading && items.isEmpty()) {
                    item {
                        Card(
                            shape = RoundedCornerShape(18.dp),
                            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(
                                modifier = Modifier.fillMaxWidth().padding(20.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                Icon(Icons.Rounded.CloudOff, contentDescription = null, modifier = Modifier.size(34.dp))
                                Text("Nenhum item carregado", fontWeight = FontWeight.Medium)
                                Text(
                                    "Toque abaixo para buscar novamente seus uploads ou digite seu e-mail/consulta acima.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                FilledTonalButton(onClick = { onRefreshAccount(query) }) {
                                    Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(modifier = Modifier.width(6.dp))
                                    Text("Recarregar meus uploads")
                                }
                            }
                        }
                    }
                }

                items(items.distinctBy { it.identifier }, key = { "account_item_${it.identifier}" }) { item ->
                    AccountItemCard(
                        item = item,
                        allowManage = true,
                        onOpenWeb = {
                            val url = "https://archive.org/details/${item.identifier}"
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        },
                        onDownload = { onDownloadFromItem(item.identifier) },
                        onUpload = { onUploadToExistingItem(item.identifier) },
                        onEdit = { onOpenMetadataEditor(item.identifier) },
                        onDelete = { itemToDelete = item }
                    )
                }
            } else if (subTab == 1) {
                if (favorites.isEmpty()) {
                    item {
                        Card(
                            shape = RoundedCornerShape(18.dp),
                            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(
                                modifier = Modifier.fillMaxWidth().padding(24.dp),
                                horizontalAlignment = Alignment.CenterHorizontally
                            ) {
                                Icon(Icons.Rounded.BookmarkBorder, contentDescription = null, modifier = Modifier.size(36.dp))
                                Spacer(modifier = Modifier.height(8.dp))
                                Text("Nenhum favorito encontrado", fontWeight = FontWeight.Medium)
                                Text(
                                    "Entre com e-mail e senha para sincronizar seus favoritos públicos/privados do Archive.org.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }
                        }
                    }
                } else {
                    items(favorites.distinctBy { it.identifier }, key = { "account_fav_${it.identifier}" }) { fav ->
                        AccountItemCard(
                            item = fav,
                            allowManage = false,
                            onOpenWeb = {
                                val url = "https://archive.org/details/${fav.identifier}"
                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                            },
                            onDownload = { onDownloadFromItem(fav.identifier) },
                            onUpload = {},
                            onEdit = {},
                            onDelete = {}
                        )
                    }
                }
            } else {
                if (userLists.isEmpty()) {
                    item {
                        Card(
                            shape = RoundedCornerShape(18.dp),
                            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(
                                modifier = Modifier.fillMaxWidth().padding(24.dp),
                                horizontalAlignment = Alignment.CenterHorizontally
                            ) {
                                Icon(Icons.Rounded.PlaylistPlay, contentDescription = null, modifier = Modifier.size(36.dp))
                                Spacer(modifier = Modifier.height(8.dp))
                                Text("Nenhuma lista encontrada", fontWeight = FontWeight.Medium)
                                Text(
                                    "Suas listas do Archive.org aparecerão aqui quando disponíveis na conta.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }
                        }
                    }
                } else {
                    items(userLists.distinctBy { it.listId.ifBlank { it.name } }, key = { "account_list_${it.listId.ifBlank { it.name }}" }) { lst ->
                        Card(
                            shape = RoundedCornerShape(16.dp),
                            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable { onOpenUserList(lst) }
                        ) {
                            Row(
                                modifier = Modifier.padding(14.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Icon(Icons.Rounded.List, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                                Spacer(modifier = Modifier.width(12.dp))
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(lst.name, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                                    Text("${lst.count} item(ns)", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showAboutDialog) {
        AlertDialog(
            onDismissRequest = { showAboutDialog = false },
            icon = { Icon(Icons.Rounded.Favorite, contentDescription = null, tint = MaterialTheme.colorScheme.primary) },
            title = { Text("Sobre o ArchiveFlow") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "ArchiveFlow v2.7.0",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(
                        "Desenvolvido por Mazokazorb • Sem anúncios, sem rastreamento.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(
                        "Contato: mazokazorb@gmail.com",
                        style = MaterialTheme.typography.bodySmall
                    )
                    Text(
                        "Apoie o desenvolvimento em ko-fi.com/mazokazorb",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.primary
                    )
                }
            },
            confirmButton = {
                Button(onClick = {
                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://ko-fi.com/mazokazorb")))
                }) {
                    Text("Apoiar no Ko-fi")
                }
            },
            dismissButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(onClick = {
                        context.startActivity(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:mazokazorb@gmail.com")))
                    }) {
                        Text("E-mail")
                    }
                    TextButton(onClick = { showAboutDialog = false }) {
                        Text("Fechar")
                    }
                }
            }
        )
    }

    itemToDelete?.let { target ->
        AlertDialog(
            onDismissRequest = { itemToDelete = null },
            icon = { Icon(Icons.Rounded.DeleteOutline, contentDescription = null, tint = MaterialTheme.colorScheme.error) },
            title = { Text("Excluir arquivos do item?") },
            text = {
                Text(
                    "Isso removerá os arquivos enviados no identificador \"${target.identifier}\" do Archive.org. Essa ação não pode ser desfeita."
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        onDeleteItem(target.identifier)
                        itemToDelete = null
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error)
                ) {
                    Text("Excluir")
                }
            },
            dismissButton = {
                TextButton(onClick = { itemToDelete = null }) {
                    Text("Cancelar")
                }
            }
        )
    }

    editingMetadata?.let { meta ->
        var title by remember(meta) { mutableStateOf(meta.title) }
        var description by remember(meta) { mutableStateOf(meta.description) }
        var collection by remember(meta) { mutableStateOf(meta.collection) }
        var subjects by remember(meta) { mutableStateOf(meta.subjects) }
        var creator by remember(meta) { mutableStateOf(meta.creator) }
        var licenseUrl by remember(meta) { mutableStateOf(meta.licenseUrl) }

        AlertDialog(
            onDismissRequest = onDismissMetadataEditor,
            title = { Text("Editar Metadados") },
            text = {
                Column(
                    modifier = Modifier.verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text(meta.identifier, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                    OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text("Título") }, singleLine = true)
                    OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text("Descrição") }, minLines = 2, maxLines = 4)
                    OutlinedTextField(value = collection, onValueChange = { collection = it }, label = { Text("Coleção") }, singleLine = true)
                    OutlinedTextField(value = creator, onValueChange = { creator = it }, label = { Text("Criador") }, singleLine = true)
                    OutlinedTextField(value = subjects, onValueChange = { subjects = it }, label = { Text("Tags (vírgula)") }, singleLine = true)
                    OutlinedTextField(value = licenseUrl, onValueChange = { licenseUrl = it }, label = { Text("URL da licença") }, singleLine = true)
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        onSaveMetadata(
                            meta.copy(
                                title = title,
                                description = description,
                                collection = collection,
                                subjects = subjects,
                                creator = creator,
                                licenseUrl = licenseUrl
                            )
                        )
                    },
                    enabled = !editingMetadataLoading
                ) {
                    Text("Salvar")
                }
            },
            dismissButton = {
                TextButton(onClick = onDismissMetadataEditor) {
                    Text("Cancelar")
                }
            }
        )
    }

    selectedListTitle?.let { listTitle ->
        AlertDialog(
            onDismissRequest = onDismissUserList,
            title = { Text(listTitle) },
            text = {
                if (listItemsLoading) {
                    Box(modifier = Modifier.fillMaxWidth().padding(20.dp), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator()
                    }
                } else if (selectedListItems.isEmpty()) {
                    Text("Nenhum item retornado para esta lista.")
                } else {
                    Column(
                        modifier = Modifier
                            .heightIn(max = 360.dp)
                            .verticalScroll(rememberScrollState()),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        selectedListItems.forEach { item ->
                            Surface(
                                shape = RoundedCornerShape(12.dp),
                                color = MaterialTheme.colorScheme.surfaceVariant,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Row(
                                    modifier = Modifier.padding(10.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(item.title, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        Text(item.identifier, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    IconButton(onClick = {
                                        onDismissUserList()
                                        onDownloadFromItem(item.identifier)
                                    }) {
                                        Icon(Icons.Rounded.Download, contentDescription = "Baixar")
                                    }
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = onDismissUserList) {
                    Text("Fechar")
                }
            }
        )
    }
}

@Composable
private fun AccountItemCard(
    item: ArchiveItemSummary,
    allowManage: Boolean,
    onOpenWeb: () -> Unit,
    onDownload: () -> Unit,
    onUpload: () -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = item.title,
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = "${item.identifier} • ${item.mediatype}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(
                        text = "${item.downloads} downloads • ${formatBytes(item.itemSizeBytes)} • ${item.publicDate}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                IconButton(onClick = onOpenWeb) {
                    Icon(Icons.Rounded.OpenInNew, contentDescription = "Abrir")
                }
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.End),
                verticalAlignment = Alignment.CenterVertically
            ) {
                if (allowManage) {
                    IconButton(onClick = onDelete) {
                        Icon(
                            Icons.Rounded.DeleteOutline,
                            contentDescription = "Excluir",
                            tint = MaterialTheme.colorScheme.error
                        )
                    }
                    IconButton(onClick = onEdit) {
                        Icon(
                            Icons.Rounded.Edit,
                            contentDescription = "Editar metadados"
                        )
                    }
                    Spacer(modifier = Modifier.weight(1f))
                }
                OutlinedButton(
                    onClick = onDownload,
                    shape = RoundedCornerShape(10.dp),
                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                ) {
                    Icon(Icons.Rounded.Download, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(modifier = Modifier.width(6.dp))
                    Text("Baixar", style = MaterialTheme.typography.labelMedium)
                }
                if (allowManage) {
                    FilledTonalButton(
                        onClick = onUpload,
                        shape = RoundedCornerShape(10.dp),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                    ) {
                        Icon(Icons.Rounded.AddCircleOutline, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Enviar", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}
