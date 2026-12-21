package com.mazokazorb.archiveflow.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mazokazorb.archiveflow.data.ArchiveItemFilesResult
import com.mazokazorb.archiveflow.data.ArchiveItemSummary
import com.mazokazorb.archiveflow.data.ArchiveRemoteFile
import com.mazokazorb.archiveflow.data.formatBytes

private class FolderBuilder(val path: String, val name: String) {
    val subFolders = linkedMapOf<String, FolderBuilder>()
    val files = mutableListOf<ArchiveRemoteFile>()
}

private sealed class TreeRow {
    data class Folder(
        val path: String,
        val name: String,
        val depth: Int,
        val descendantFileNames: List<String>,
        val totalBytes: Long
    ) : TreeRow()

    data class FileRow(
        val file: ArchiveRemoteFile,
        val shortName: String,
        val depth: Int
    ) : TreeRow()
}

private fun buildVisibleTreeRows(
    files: List<ArchiveRemoteFile>,
    expandedFolders: Set<String>
): List<TreeRow> {
    val root = FolderBuilder("", "")
    for (file in files) {
        val parts = file.name.split("/").filter { it.isNotEmpty() }
        if (parts.size <= 1) {
            root.files.add(file)
        } else {
            var current = root
            var runningPath = ""
            for (i in 0 until parts.size - 1) {
                val seg = parts[i]
                runningPath = if (runningPath.isEmpty()) seg else "$runningPath/$seg"
                current = current.subFolders.getOrPut(seg) { FolderBuilder(runningPath, seg) }
            }
            current.files.add(file)
        }
    }

    fun collectStats(node: FolderBuilder): Pair<List<String>, Long> {
        val names = mutableListOf<String>()
        var bytes = 0L
        node.files.forEach {
            names.add(it.name)
            bytes += it.sizeBytes
        }
        node.subFolders.values.forEach { child ->
            val (cNames, cBytes) = collectStats(child)
            names.addAll(cNames)
            bytes += cBytes
        }
        return names to bytes
    }

    val rows = mutableListOf<TreeRow>()
    fun walk(node: FolderBuilder, depth: Int) {
        node.subFolders.values.sortedBy { it.name.lowercase() }.forEach { folder ->
            val (descNames, descBytes) = collectStats(folder)
            rows.add(
                TreeRow.Folder(
                    path = folder.path,
                    name = folder.name,
                    depth = depth,
                    descendantFileNames = descNames,
                    totalBytes = descBytes
                )
            )
            if (folder.path in expandedFolders) {
                walk(folder, depth + 1)
            }
        }
        node.files.sortedBy { it.name.lowercase() }.forEach { file ->
            rows.add(
                TreeRow.FileRow(
                    file = file,
                    shortName = file.name.substringAfterLast("/"),
                    depth = depth
                )
            )
        }
    }
    walk(root, 0)
    return rows
}

@Composable
fun DownloadScreen(
    inputValue: String,
    userItems: List<ArchiveItemSummary>,
    itemResult: ArchiveItemFilesResult?,
    isLoading: Boolean,
    errorMessage: String?,
    onInputChange: (String) -> Unit,
    onLookupItem: (String) -> Unit,
    onClearSelection: () -> Unit,
    onDeleteRemoteFile: (String, String) -> Unit,
    onStartDownload: (String, String, List<ArchiveRemoteFile>, Boolean) -> Unit
) {
    var hideSystemFiles by remember { mutableStateOf(true) }
    var skipExisting by remember { mutableStateOf(true) }
    var fileToDelete by remember { mutableStateOf<ArchiveRemoteFile?>(null) }
    val isOwnItem = remember(itemResult?.identifier, userItems) {
        val id = itemResult?.identifier ?: ""
        id.isNotBlank() && userItems.any { it.identifier == id }
    }
    val expandedFolders = remember(itemResult?.identifier) { mutableStateListOf<String>() }
    val selectedNames = remember(itemResult?.identifier) {
        mutableStateListOf<String>().apply {
            itemResult?.files?.filter { it.source != "metadata" }?.forEach { add(it.name) }
        }
    }

    val filteredFiles = remember(itemResult, hideSystemFiles) {
        val all = itemResult?.files ?: emptyList()
        if (hideSystemFiles) {
            all.filterNot {
                it.source == "metadata" ||
                    it.name.endsWith("_meta.xml") ||
                    it.name.endsWith("_files.xml") ||
                    it.name.endsWith("_meta.sqlite")
            }
        } else {
            all
        }
    }

    val allFolderPaths = remember(filteredFiles) {
        filteredFiles.mapNotNull { f ->
            val parts = f.name.split("/").filter { it.isNotEmpty() }
            if (parts.size <= 1) null else parts.dropLast(1).runningReduce { acc, s -> "$acc/$s" }
        }.flatten().distinct()
    }

    val treeRows = remember(filteredFiles, expandedFolders.toList()) {
        buildVisibleTreeRows(filteredFiles, expandedFolders.toSet())
    }

    val selectedFiles = filteredFiles.filter { it.name in selectedNames }
    val totalSelectedBytes = selectedFiles.sumOf { it.sizeBytes }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        contentPadding = PaddingValues(vertical = 12.dp)
    ) {
        item {
            Text(
                text = "Baixar Arquivos",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold
            )
            Text(
                text = "Cole um link do Archive.org ou escolha um item da sua conta",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }

        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                OutlinedTextField(
                    value = inputValue,
                    onValueChange = onInputChange,
                    label = { Text("Link ou identificador") },
                    placeholder = { Text("https://archive.org/details/...") },
                    singleLine = true,
                    trailingIcon = {
                        if (inputValue.isNotEmpty() || itemResult != null) {
                            IconButton(onClick = onClearSelection) {
                                Icon(Icons.Rounded.Close, contentDescription = "Limpar seleção")
                            }
                        }
                    },
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.weight(1f)
                )
                FilledIconButton(
                    onClick = { onLookupItem(inputValue) },
                    enabled = inputValue.isNotBlank() && !isLoading,
                    modifier = Modifier.size(52.dp)
                ) {
                    Icon(Icons.Rounded.Search, contentDescription = "Carregar arquivos")
                }
            }
        }

        if (userItems.isNotEmpty()) {
            item {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(userItems.distinctBy { it.identifier }.take(10), key = { "download_user_item_${it.identifier}" }) { item ->
                        val isSelected = itemResult?.identifier == item.identifier
                        FilterChip(
                            selected = isSelected,
                            onClick = {
                                if (isSelected) {
                                    onClearSelection()
                                } else {
                                    onInputChange(item.identifier)
                                    onLookupItem(item.identifier)
                                }
                            },
                            label = {
                                Text(
                                    text = item.title,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            },
                            leadingIcon = {
                                Icon(Icons.Rounded.Folder, contentDescription = null, modifier = Modifier.size(16.dp))
                            }
                        )
                    }
                }
            }
        }

        if (isLoading) {
            item {
                Box(modifier = Modifier.fillMaxWidth().padding(28.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator()
                }
            }
        }

        if (!errorMessage.isNullOrBlank()) {
            item {
                Surface(
                    shape = RoundedCornerShape(14.dp),
                    color = MaterialTheme.colorScheme.errorContainer,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = errorMessage,
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(14.dp)
                    )
                }
            }
        }

        if (itemResult != null && !isLoading) {
            item {
                Surface(
                    shape = RoundedCornerShape(18.dp),
                    color = MaterialTheme.colorScheme.surface,
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.35f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = itemResult.title,
                                    style = MaterialTheme.typography.titleMedium,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Text(
                                    text = "${itemResult.identifier} • ${filteredFiles.size} arquivo(s)",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            }
                            IconButton(onClick = onClearSelection) {
                                Icon(Icons.Rounded.Close, contentDescription = "Fechar seleção")
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            FilterChip(
                                selected = hideSystemFiles,
                                onClick = { hideSystemFiles = !hideSystemFiles },
                                label = { Text("Ocultar sistema", style = MaterialTheme.typography.labelMedium) }
                            )
                            FilterChip(
                                selected = skipExisting,
                                onClick = { skipExisting = !skipExisting },
                                label = { Text("Pular já baixados", style = MaterialTheme.typography.labelMedium) }
                            )
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.End
                        ) {
                            TextButton(onClick = {
                                selectedNames.clear()
                                filteredFiles.forEach { selectedNames.add(it.name) }
                            }) {
                                Text("Todos")
                            }
                            TextButton(onClick = { selectedNames.clear() }) {
                                Text("Limpar")
                            }
                        }

                        if (allFolderPaths.isNotEmpty()) {
                            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                TextButton(
                                    onClick = {
                                        expandedFolders.clear()
                                        expandedFolders.addAll(allFolderPaths)
                                    },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp)
                                ) {
                                    Icon(Icons.Rounded.UnfoldMore, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(modifier = Modifier.width(4.dp))
                                    Text("Expandir pastas", style = MaterialTheme.typography.labelMedium)
                                }
                                TextButton(
                                    onClick = { expandedFolders.clear() },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp)
                                ) {
                                    Icon(Icons.Rounded.UnfoldLess, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(modifier = Modifier.width(4.dp))
                                    Text("Recolher", style = MaterialTheme.typography.labelMedium)
                                }
                            }
                        }
                    }
                }
            }

            // Soft unified tree container
            item {
                Surface(
                    shape = RoundedCornerShape(18.dp),
                    color = MaterialTheme.colorScheme.surface,
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.35f)),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.fillMaxWidth()) {
                        treeRows.forEachIndexed { idx, row ->
                            when (row) {
                                is TreeRow.Folder -> {
                                    val isExpanded = row.path in expandedFolders
                                    val selectedInFolder = row.descendantFileNames.count { it in selectedNames }
                                    val triState = when {
                                        selectedInFolder == 0 -> ToggleableState.Off
                                        selectedInFolder == row.descendantFileNames.size -> ToggleableState.On
                                        else -> ToggleableState.Indeterminate
                                    }

                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable {
                                                if (isExpanded) expandedFolders.remove(row.path) else expandedFolders.add(row.path)
                                            }
                                            .padding(
                                                start = (8 + row.depth * 18).dp,
                                                end = 12.dp,
                                                top = 8.dp,
                                                bottom = 8.dp
                                            ),
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Icon(
                                            imageVector = if (isExpanded) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight,
                                            contentDescription = null,
                                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                            modifier = Modifier.size(20.dp)
                                        )
                                        TriStateCheckbox(
                                            state = triState,
                                            onClick = {
                                                if (triState == ToggleableState.On) {
                                                    selectedNames.removeAll(row.descendantFileNames.toSet())
                                                } else {
                                                    row.descendantFileNames.forEach { name ->
                                                        if (name !in selectedNames) selectedNames.add(name)
                                                    }
                                                }
                                            }
                                        )
                                        Icon(
                                            imageVector = if (isExpanded) Icons.Rounded.FolderOpen else Icons.Rounded.Folder,
                                            contentDescription = null,
                                            tint = MaterialTheme.colorScheme.secondary,
                                            modifier = Modifier.size(20.dp)
                                        )
                                        Spacer(modifier = Modifier.width(8.dp))
                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = row.name,
                                                style = MaterialTheme.typography.bodyMedium,
                                                fontWeight = FontWeight.SemiBold,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis
                                            )
                                            Text(
                                                text = "${row.descendantFileNames.size} arquivo(s) • ${formatBytes(row.totalBytes)}",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        }
                                    }
                                }

                                is TreeRow.FileRow -> {
                                    val checked = row.file.name in selectedNames
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable {
                                                if (checked) selectedNames.remove(row.file.name) else selectedNames.add(row.file.name)
                                            }
                                            .padding(
                                                start = (14 + row.depth * 18).dp,
                                                end = 12.dp,
                                                top = 6.dp,
                                                bottom = 6.dp
                                            ),
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Checkbox(
                                            checked = checked,
                                            onCheckedChange = { isChecked ->
                                                if (isChecked) {
                                                    if (row.file.name !in selectedNames) selectedNames.add(row.file.name)
                                                } else {
                                                    selectedNames.remove(row.file.name)
                                                }
                                            }
                                        )
                                        Icon(
                                            imageVector = Icons.Rounded.InsertDriveFile,
                                            contentDescription = null,
                                            tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                                            modifier = Modifier.size(18.dp)
                                        )
                                        Spacer(modifier = Modifier.width(8.dp))
                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = row.shortName,
                                                style = MaterialTheme.typography.bodyMedium,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis
                                            )
                                            Text(
                                                text = "${formatBytes(row.file.sizeBytes)}${if (row.file.format.isNotBlank()) " • ${row.file.format}" else ""}",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        }
                                        if (isOwnItem && row.file.source != "metadata") {
                                            IconButton(onClick = { fileToDelete = row.file }) {
                                                Icon(
                                                    Icons.Rounded.DeleteOutline,
                                                    contentDescription = "Excluir arquivo do item",
                                                    tint = MaterialTheme.colorScheme.error,
                                                    modifier = Modifier.size(18.dp)
                                                )
                                            }
                                        }
                                    }
                                }
                            }
                            if (idx < treeRows.lastIndex) {
                                HorizontalDivider(
                                    thickness = 0.5.dp,
                                    color = MaterialTheme.colorScheme.outline.copy(alpha = 0.2f),
                                    modifier = Modifier.padding(horizontal = 12.dp)
                                )
                            }
                        }
                    }
                }
            }

            item {
                Button(
                    onClick = {
                        onStartDownload(itemResult.identifier, itemResult.title, selectedFiles, skipExisting)
                    },
                    enabled = selectedFiles.isNotEmpty(),
                    shape = RoundedCornerShape(16.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(54.dp)
                ) {
                    Icon(Icons.Rounded.Download, contentDescription = null)
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = "Baixar ${selectedFiles.size} arquivo(s) (${formatBytes(totalSelectedBytes)})",
                        fontWeight = FontWeight.SemiBold
                    )
                }
                Spacer(modifier = Modifier.height(4.dp))
                Text(
                    text = "Salvo em Downloads/ArchiveFlow/${itemResult.identifier}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }

    fileToDelete?.let { target ->
        val ident = itemResult?.identifier ?: ""
        AlertDialog(
            onDismissRequest = { fileToDelete = null },
            icon = { Icon(Icons.Rounded.DeleteOutline, contentDescription = null, tint = MaterialTheme.colorScheme.error) },
            title = { Text("Excluir arquivo do item?") },
            text = { Text("Isso removerá '${target.name}' permanentemente de $ident.") },
            confirmButton = {
                Button(
                    onClick = {
                        onDeleteRemoteFile(ident, target.name)
                        selectedNames.remove(target.name)
                        fileToDelete = null
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error)
                ) {
                    Text("Excluir")
                }
            },
            dismissButton = {
                TextButton(onClick = { fileToDelete = null }) {
                    Text("Cancelar")
                }
            }
        )
    }
}
