package com.mazokazorb.archiveflow.ui.screens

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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mazokazorb.archiveflow.data.ArchiveItemFilesResult
import com.mazokazorb.archiveflow.data.ArchiveItemSummary
import com.mazokazorb.archiveflow.data.ArchiveRemoteFile
import com.mazokazorb.archiveflow.data.formatBytes

@Composable
fun DownloadScreen(
    inputValue: String,
    userItems: List<ArchiveItemSummary>,
    itemResult: ArchiveItemFilesResult?,
    isLoading: Boolean,
    errorMessage: String?,
    onInputChange: (String) -> Unit,
    onLookupItem: (String) -> Unit,
    onStartDownload: (String, String, List<ArchiveRemoteFile>) -> Unit
) {
    val selectedNames = remember(itemResult?.identifier) {
        mutableStateListOf<String>().apply {
            itemResult?.files?.filter { it.source != "metadata" }?.forEach { add(it.name) }
        }
    }

    val selectedFiles = itemResult?.files?.filter { it.name in selectedNames } ?: emptyList()
    val totalSelectedBytes = selectedFiles.sumOf { it.sizeBytes }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        contentPadding = PaddingValues(vertical = 12.dp)
    ) {
        item {
            Text(
                text = "Baixar Arquivos",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold
            )
            Text(
                text = "Cole um link do Archive.org ou escolha um identificador da sua conta",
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
                Text(
                    text = "Atalhos da sua conta",
                    style = MaterialTheme.typography.labelLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                Spacer(modifier = Modifier.height(6.dp))
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(userItems.take(10), key = { it.identifier }) { item ->
                        AssistChip(
                            onClick = {
                                onInputChange(item.identifier)
                                onLookupItem(item.identifier)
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
                Card(
                    shape = RoundedCornerShape(18.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            text = itemResult.title,
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold
                        )
                        Text(
                            text = "${itemResult.identifier} • ${itemResult.files.size} arquivo(s)",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            TextButton(onClick = {
                                selectedNames.clear()
                                itemResult.files.forEach { selectedNames.add(it.name) }
                            }) {
                                Text("Marcar todos")
                            }
                            TextButton(onClick = { selectedNames.clear() }) {
                                Text("Limpar")
                            }
                        }
                    }
                }
            }

            items(itemResult.files, key = { it.name }) { file ->
                val checked = file.name in selectedNames
                Card(
                    shape = RoundedCornerShape(14.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            if (checked) selectedNames.remove(file.name) else selectedNames.add(file.name)
                        }
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Checkbox(
                            checked = checked,
                            onCheckedChange = { isChecked ->
                                if (isChecked) {
                                    if (file.name !in selectedNames) selectedNames.add(file.name)
                                } else {
                                    selectedNames.remove(file.name)
                                }
                            }
                        )
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = file.name,
                                style = MaterialTheme.typography.bodyMedium,
                                fontWeight = FontWeight.Medium,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            Text(
                                text = "${formatBytes(file.sizeBytes)}${if (file.format.isNotBlank()) " • ${file.format}" else ""}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }
                }
            }

            item {
                Button(
                    onClick = {
                        onStartDownload(itemResult.identifier, itemResult.title, selectedFiles)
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
                    text = "Os arquivos são salvos na pasta Downloads/ArchiveFlow/${itemResult.identifier} do seu celular.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}
