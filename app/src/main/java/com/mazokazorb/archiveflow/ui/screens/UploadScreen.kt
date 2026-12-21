package com.mazokazorb.archiveflow.ui.screens

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import com.mazokazorb.archiveflow.data.ArchiveItemSummary
import com.mazokazorb.archiveflow.data.MetadataPreset
import com.mazokazorb.archiveflow.data.PickedFile
import com.mazokazorb.archiveflow.data.UploadMetadata
import com.mazokazorb.archiveflow.data.formatBytes
import java.util.UUID
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
fun UploadScreen(
    pickedFiles: List<PickedFile>,
    userItems: List<ArchiveItemSummary>,
    itemsLoading: Boolean,
    userEmail: String,
    preselectedExistingId: String?,
    identifierAvailable: Boolean?,
    checkingIdentifier: Boolean,
    presets: List<MetadataPreset>,
    existingRemoteFiles: Set<String>,
    onConsumePreselected: () -> Unit,
    onRefreshUserItems: (String) -> Unit,
    onAddFiles: (List<Uri>) -> Unit,
    onRemoveFile: (Uri) -> Unit,
    onRenameFile: (Uri, String) -> Unit,
    onSavePreset: (MetadataPreset) -> Unit,
    onDeletePreset: (String) -> Unit,
    onCheckIdentifier: (String) -> Unit,
    onIdentifierChanged: () -> Unit,
    onStartUpload: (UploadMetadata) -> Unit
) {
    var isExistingMode by remember { mutableStateOf(false) }
    var identifier by remember { mutableStateOf("") }
    var existingMenuExpanded by remember { mutableStateOf(false) }
    var title by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var mediatype by remember { mutableStateOf("opensource") }
    var collection by remember { mutableStateOf("opensource") }
    var subjects by remember { mutableStateOf("") }
    var creator by remember { mutableStateOf("") }
    var licenseExpanded by remember { mutableStateOf(false) }
    var selectedLicenseLabel by remember { mutableStateOf("Sem licença específica") }
    var selectedLicenseUrl by remember { mutableStateOf("") }
    var queueDerive by remember { mutableStateOf(true) }
    var renamingFile by remember { mutableStateOf<PickedFile?>(null) }
    var renameText by remember { mutableStateOf("") }
    var showSavePresetDialog by remember { mutableStateOf(false) }
    var presetNameText by remember { mutableStateOf("") }

    LaunchedEffect(preselectedExistingId) {
        if (!preselectedExistingId.isNullOrBlank()) {
            isExistingMode = true
            identifier = preselectedExistingId
            onCheckIdentifier(preselectedExistingId)
            onConsumePreselected()
        }
    }

    val mediaTypes = listOf(
        "opensource" to "Software / Geral",
        "texts" to "Textos / PDF",
        "audio" to "Áudio",
        "movies" to "Vídeo",
        "image" to "Imagem",
        "data" to "Dados"
    )

    val licenses = listOf(
        "Sem licença específica" to "",
        "CC0 1.0 (Domínio Público)" to "https://creativecommons.org/publicdomain/zero/1.0/",
        "CC BY 4.0" to "https://creativecommons.org/licenses/by/4.0/",
        "CC BY-SA 4.0" to "https://creativecommons.org/licenses/by-sa/4.0/",
        "CC BY-NC 4.0" to "https://creativecommons.org/licenses/by-nc/4.0/"
    )

    val filePicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenMultipleDocuments()
    ) { uris ->
        if (uris.isNotEmpty()) {
            onAddFiles(uris)
        }
    }

    val totalBytes = pickedFiles.sumOf { it.sizeBytes }
    val identifierClean = remember(identifier) {
        java.text.Normalizer.normalize(identifier.trim(), java.text.Normalizer.Form.NFD)
            .replace(Regex("\\p{InCombiningDiacriticalMarks}+"), "")
            .lowercase(Locale.ROOT)
            .replace(Regex("[^a-z0-9._-]+"), "-")
            .replace(Regex("-+"), "-")
            .trim('-', '.', '_')
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        Text(
            text = "Novo Upload",
            style = MaterialTheme.typography.headlineSmall,
            fontWeight = FontWeight.Bold
        )

        SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
            SegmentedButton(
                selected = !isExistingMode,
                onClick = {
                    isExistingMode = false
                    onIdentifierChanged()
                },
                shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2)
            ) {
                Text("Criar novo item")
            }
            SegmentedButton(
                selected = isExistingMode,
                onClick = {
                    isExistingMode = true
                    onIdentifierChanged()
                    if (userItems.isEmpty() && userEmail.contains("@")) {
                        onRefreshUserItems(userEmail)
                    }
                },
                shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2)
            ) {
                Text("Item existente")
            }
        }

        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column {
                        Text("Arquivos selecionados", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                        Text(
                            text = if (pickedFiles.isEmpty()) "Nenhum arquivo adicionado" else "${pickedFiles.size} arquivo(s) • ${formatBytes(totalBytes)}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    FilledTonalButton(
                        onClick = { filePicker.launch(arrayOf("*/*")) },
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Icon(Icons.Rounded.Add, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Adicionar")
                    }
                }

                pickedFiles.forEach { file ->
                    val targetName = file.remoteName.ifBlank { file.displayName }
                    val willOverwrite = isExistingMode && (targetName in existingRemoteFiles)
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = MaterialTheme.colorScheme.surfaceVariant,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                Icons.Rounded.InsertDriveFile,
                                contentDescription = null,
                                tint = if (willOverwrite) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary
                            )
                            Spacer(modifier = Modifier.width(10.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = targetName,
                                    style = MaterialTheme.typography.bodyMedium,
                                    fontWeight = FontWeight.Medium,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Text(
                                    text = buildString {
                                        append(formatBytes(file.sizeBytes))
                                        if (targetName != file.displayName) append(" • orig: ${file.displayName}")
                                        if (willOverwrite) append(" • Já existe no item")
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = if (willOverwrite) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            IconButton(onClick = {
                                renamingFile = file
                                renameText = targetName
                            }) {
                                Icon(Icons.Rounded.Edit, contentDescription = "Renomear caminho remoto", modifier = Modifier.size(18.dp))
                            }
                            IconButton(onClick = { onRemoveFile(file.uri) }) {
                                Icon(Icons.Rounded.Close, contentDescription = "Remover")
                            }
                        }
                    }
                }
            }
        }

        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = if (isExistingMode) "Item de Destino na Sua Conta" else "Detalhes do Item",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    if (!isExistingMode) {
                        TextButton(onClick = {
                            presetNameText = ""
                            showSavePresetDialog = true
                        }) {
                            Icon(Icons.Rounded.BookmarkAdd, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text("Salvar modelo")
                        }
                    }
                }
                if (!isExistingMode && presets.isNotEmpty()) {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(presets.distinctBy { it.id }, key = { "preset_${it.id}" }) { p ->
                            InputChip(
                                selected = false,
                                onClick = {
                                    mediatype = p.mediatype
                                    collection = p.collection
                                    subjects = p.subjects
                                    creator = p.creator
                                    selectedLicenseUrl = p.licenseUrl
                                    selectedLicenseLabel = licenses.firstOrNull { it.second == p.licenseUrl }?.first ?: "Sem licença específica"
                                    queueDerive = p.queueDerive
                                },
                                label = { Text(p.name) },
                                trailingIcon = {
                                    IconButton(
                                        onClick = { onDeletePreset(p.id) },
                                        modifier = Modifier.size(18.dp)
                                    ) {
                                        Icon(Icons.Rounded.Close, contentDescription = "Excluir modelo", modifier = Modifier.size(14.dp))
                                    }
                                }
                            )
                        }
                    }
                }

                if (isExistingMode) {
                    ExposedDropdownMenuBox(
                        expanded = existingMenuExpanded,
                        onExpandedChange = { existingMenuExpanded = it }
                    ) {
                        OutlinedTextField(
                            value = identifier,
                            onValueChange = {
                                identifier = it
                                onIdentifierChanged()
                            },
                            label = { Text("Selecionar ou digitar identificador") },
                            placeholder = { Text("Toque para escolher um item seu") },
                            trailingIcon = {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    if (itemsLoading) {
                                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                                    } else if (userEmail.contains("@")) {
                                        IconButton(onClick = { onRefreshUserItems(userEmail) }) {
                                            Icon(Icons.Rounded.Refresh, contentDescription = "Atualizar itens")
                                        }
                                    }
                                    ExposedDropdownMenuDefaults.TrailingIcon(expanded = existingMenuExpanded)
                                }
                            },
                            supportingText = {
                                when {
                                    checkingIdentifier -> Text("Verificando item no Archive.org...")
                                    identifierAvailable == false -> Text("Item encontrado! Novos arquivos serão adicionados.", color = MaterialTheme.colorScheme.primary)
                                    identifierAvailable == true -> Text("Atenção: este identificador ainda não existe.", color = MaterialTheme.colorScheme.error)
                                    else -> Text("Os metadados originais do item serão preservados.")
                                }
                            },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier
                                .menuAnchor()
                                .fillMaxWidth()
                        )
                        ExposedDropdownMenu(
                            expanded = existingMenuExpanded && userItems.isNotEmpty(),
                            onDismissRequest = { existingMenuExpanded = false }
                        ) {
                            userItems.forEach { item ->
                                DropdownMenuItem(
                                    text = {
                                        Column {
                                            Text(
                                                text = item.title,
                                                fontWeight = FontWeight.Medium,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis
                                            )
                                            Text(
                                                text = "${item.identifier} • ${item.mediatype}",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        }
                                    },
                                    onClick = {
                                        identifier = item.identifier
                                        existingMenuExpanded = false
                                        onCheckIdentifier(item.identifier)
                                    }
                                )
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Processamento automático (Derive)", style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
                            Text(
                                "Atualiza miniaturas e formatos derivados após adicionar os arquivos",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Switch(checked = queueDerive, onCheckedChange = { queueDerive = it })
                    }
                } else {
                    OutlinedTextField(
                        value = identifier,
                        onValueChange = {
                            identifier = it
                            onIdentifierChanged()
                        },
                        label = { Text("Identificador único (URL no Archive.org)") },
                        placeholder = { Text("ex: meu-backup-2026") },
                        supportingText = {
                            when {
                                checkingIdentifier -> Text("Verificando disponibilidade...")
                                identifierAvailable == true -> Text("Identificador disponível!", color = MaterialTheme.colorScheme.primary)
                                identifierAvailable == false -> Text("Item já existe (use 'Item existente' ou outro nome).", color = MaterialTheme.colorScheme.secondary)
                                else -> Text("archive.org/details/${identifierClean.ifBlank { "..." }}")
                            }
                        },
                        trailingIcon = {
                            Row {
                                IconButton(onClick = {
                                    val stamp = SimpleDateFormat("yyyyMMdd-HHmm", Locale.getDefault()).format(Date())
                                    val base = title.ifBlank { "item" }
                                        .lowercase()
                                        .replace(Regex("[^a-z0-9]+"), "-")
                                        .trim('-')
                                        .take(24)
                                    identifier = "$base-$stamp"
                                    onIdentifierChanged()
                                }) {
                                    Icon(Icons.Rounded.AutoAwesome, contentDescription = "Gerar ID")
                                }
                                IconButton(
                                    onClick = { if (identifierClean.isNotBlank()) onCheckIdentifier(identifierClean) },
                                    enabled = identifierClean.isNotBlank() && !checkingIdentifier
                                ) {
                                    Icon(Icons.Rounded.Verified, contentDescription = "Verificar disponibilidade")
                                }
                            }
                        },
                        singleLine = true,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth()
                    )

                    OutlinedTextField(
                        value = title,
                        onValueChange = { title = it },
                        label = { Text("Título") },
                        singleLine = true,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth()
                    )

                    OutlinedTextField(
                        value = description,
                        onValueChange = { description = it },
                        label = { Text("Descrição") },
                        minLines = 3,
                        maxLines = 5,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth()
                    )

                    Text("Tipo de mídia", style = MaterialTheme.typography.labelLarge)
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        mediaTypes.forEach { (key, label) ->
                            FilterChip(
                                selected = mediatype == key,
                                onClick = {
                                    mediatype = key
                                    collection = when (key) {
                                        "audio" -> "opensource_audio"
                                        "movies" -> "opensource_movies"
                                        "texts" -> "opensource"
                                        "image" -> "community_images"
                                        else -> "opensource"
                                    }
                                },
                                label = { Text(label) }
                            )
                        }
                    }

                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                        OutlinedTextField(
                            value = collection,
                            onValueChange = { collection = it },
                            label = { Text("Coleção") },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier.weight(1f)
                        )
                        OutlinedTextField(
                            value = creator,
                            onValueChange = { creator = it },
                            label = { Text("Criador") },
                            singleLine = true,
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier.weight(1f)
                        )
                    }

                    OutlinedTextField(
                        value = subjects,
                        onValueChange = { subjects = it },
                        label = { Text("Tags (separadas por vírgula)") },
                        placeholder = { Text("backup, android, arquivo") },
                        singleLine = true,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth()
                    )

                    ExposedDropdownMenuBox(
                        expanded = licenseExpanded,
                        onExpandedChange = { licenseExpanded = it }
                    ) {
                        OutlinedTextField(
                            value = selectedLicenseLabel,
                            onValueChange = {},
                            readOnly = true,
                            label = { Text("Licença") },
                            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = licenseExpanded) },
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier
                                .menuAnchor()
                                .fillMaxWidth()
                        )
                        ExposedDropdownMenu(
                            expanded = licenseExpanded,
                            onDismissRequest = { licenseExpanded = false }
                        ) {
                            licenses.forEach { (label, url) ->
                                DropdownMenuItem(
                                    text = { Text(label) },
                                    onClick = {
                                        selectedLicenseLabel = label
                                        selectedLicenseUrl = url
                                        licenseExpanded = false
                                    }
                                )
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Processamento automático (Derive)", style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
                            Text(
                                "Gera miniaturas e formatos derivados no servidor após o envio",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        Switch(checked = queueDerive, onCheckedChange = { queueDerive = it })
                    }
                }
            }
        }

        Button(
            onClick = {
                onStartUpload(
                    UploadMetadata(
                        identifier = identifierClean,
                        isExistingItem = isExistingMode,
                        title = if (isExistingMode) identifierClean else title.ifBlank { identifierClean },
                        description = description,
                        mediatype = mediatype,
                        collection = collection.ifBlank { "opensource" },
                        subjects = subjects,
                        creator = creator,
                        licenseUrl = selectedLicenseUrl,
                        queueDerive = queueDerive
                    )
                )
                identifier = ""
                title = ""
                description = ""
                subjects = ""
            },
            enabled = pickedFiles.isNotEmpty() && identifierClean.length >= 3,
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(54.dp)
        ) {
            Icon(Icons.Rounded.CloudUpload, contentDescription = null)
            Spacer(modifier = Modifier.width(8.dp))
            Text(
                text = if (isExistingMode) "Adicionar Arquivos ao Item" else "Iniciar Upload em Segundo Plano",
                fontWeight = FontWeight.SemiBold
            )
        }

        Spacer(modifier = Modifier.height(12.dp))
    }

    renamingFile?.let { file ->
        AlertDialog(
            onDismissRequest = { renamingFile = null },
            title = { Text("Nome / subpasta no Archive.org") },
            text = {
                OutlinedTextField(
                    value = renameText,
                    onValueChange = { renameText = it },
                    label = { Text("Ex: capas/cover.jpg") },
                    singleLine = true,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth()
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        onRenameFile(file.uri, renameText)
                        renamingFile = null
                    },
                    enabled = renameText.isNotBlank()
                ) {
                    Text("Aplicar")
                }
            },
            dismissButton = {
                TextButton(onClick = { renamingFile = null }) {
                    Text("Cancelar")
                }
            }
        )
    }

    if (showSavePresetDialog) {
        AlertDialog(
            onDismissRequest = { showSavePresetDialog = false },
            title = { Text("Salvar modelo de metadados") },
            text = {
                OutlinedTextField(
                    value = presetNameText,
                    onValueChange = { presetNameText = it },
                    label = { Text("Nome do modelo") },
                    placeholder = { Text("Ex: Backups PDF") },
                    singleLine = true,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth()
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        onSavePreset(
                            MetadataPreset(
                                id = UUID.randomUUID().toString().take(8),
                                name = presetNameText.trim(),
                                mediatype = mediatype,
                                collection = collection.ifBlank { "opensource" },
                                subjects = subjects,
                                creator = creator,
                                licenseUrl = selectedLicenseUrl,
                                queueDerive = queueDerive
                            )
                        )
                        showSavePresetDialog = false
                    },
                    enabled = presetNameText.isNotBlank()
                ) {
                    Text("Salvar")
                }
            },
            dismissButton = {
                TextButton(onClick = { showSavePresetDialog = false }) {
                    Text("Cancelar")
                }
            }
        )
    }
}
