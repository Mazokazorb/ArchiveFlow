# Diagnóstico de Causa Raiz — `IllegalArgumentException: Key "active_${it.jobId}" was already used`

## Causa Raiz
Em `MetricsScreen.kt` (linhas 171 e 237), as chaves da `LazyColumn` estavam escritas com o cifrão escapado:

```kotlin
items(dedupedActive, key = { "active_\${it.jobId}" })
items(visibleHistory, key = { "history_\${it.jobId}" })
```

Por causa da barra invertida (`\$`), o compilador Kotlin tratava `${it.jobId}` como texto literal em vez de interpolação de string. Com apenas 1 item ativo ou 1 item no histórico, a chave literal `"active_${it.jobId}"` aparecia uma única vez. Ao enfileirar múltiplos episódios (ex.: 15 episódios) ou acumular múltiplos registros no histórico, o segundo item recebia exatamente a mesma chave literal, disparando `java.lang.IllegalArgumentException: Key "active_${it.jobId}" was already used.` no runtime do Jetpack Compose.

## Correções Aplicadas
1. **Unicidade e interpolação real de chaves (`JobQueueState.kt` + `MetricsScreen.kt`)**:
   - Criado `JobQueueState.activeKey(jobId)` (`"active_$jobId"`) e `JobQueueState.historyKey(jobId)` (`"history_$jobId"`), eliminando o escape acidental.
   - Adicionadas chaves explícitas e estáveis também aos blocos `item(...)` estáticos da `MetricsScreen`.
   - `AccountScreen.kt`, `DownloadScreen.kt` e `UploadScreen.kt` também passaram a deduplicar listas e usar chaves com namespace próprio (`account_item_`, `account_fav_`, `account_list_`, `download_user_item_`, `preset_`).

2. **Consistência na origem dos dados (`ArchiveWorkerService.kt` + `JobHistoryRepository.kt`)**:
   - `JobHistoryRepository` agora é `@Synchronized` e deduplica registros por `jobId` em `loadHistory()`.
   - `ArchiveWorkerService` usa `JobQueueState.upsertJob`, `JobQueueState.updateJob`, `JobQueueState.moveJobToActive` e `stateLock` em `finalizeFinishedJobs()` para impedir condições de corrida quando múltiplos uploads terminam simultaneamente em `Dispatchers.IO`.
   - `JobQueueState.partitionForMetrics(activeJobs, historyJobs)` garante que nenhum `jobId` apareça simultaneamente em ativos e histórico durante transições.

## Cobertura de Testes (`JobQueueStateTest.kt`)
- Dois jobs com identificadores diferentes geram chaves distintas.
- Inserção duplicada do mesmo `jobId` preserva apenas uma entrada e uma chave.
- Atualizações e finalizações concorrentes em múltiplas threads mantêm zero duplicatas.
- Movimentação entre categorias (ativo ↔ histórico) remove da origem antes de inserir no destino.
- Recomposições sucessivas da `LazyColumn` nunca emitem chaves duplicadas.
