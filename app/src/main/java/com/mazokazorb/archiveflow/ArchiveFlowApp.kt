package com.mazokazorb.archiveflow

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class ArchiveFlowApp : Application() {

    companion object {
        const val UPLOAD_CHANNEL_ID = "archiveflow_uploads"
    }

    override fun onCreate() {
        super.onCreate()
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        createNotificationChannel()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                UPLOAD_CHANNEL_ID,
                "Transferências do ArchiveFlow",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Acompanhamento em segundo plano de envios e downloads do Internet Archive"
            }
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(channel)
        }
    }
}
