package com.example.watch.presentation

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.wear.compose.material3.Button
import androidx.wear.compose.material3.ButtonDefaults
import androidx.wear.compose.material3.Text
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.database.FirebaseDatabase

private const val DB_URL = "https://firebasedatabase.app"
private const val FAMILY_ID = "fam_01"

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        try {
            if (FirebaseApp.getApps(this).isEmpty()) {
                val options = FirebaseOptions.Builder()
                    .setApiKey("AIzaSyBBHIfaPFsHwinZtth1WZFOeq0J0ekEasE")
                    .setApplicationId("1:795566574798:android:bd6a97dad4d3a29b06949f")
                    .setProjectId("safehome-ac187")
                    .setDatabaseUrl(DB_URL)
                    .build()
                FirebaseApp.initializeApp(this, options)
            }
        } catch (e: Exception) {
            e.printStackTrace()
        }

        setContent {
            WatchSafeHomeScreen()
        }
    }
}

@Composable
fun WatchSafeHomeScreen() {
    var alertSent by remember { mutableStateOf(false) }

    fun sendWatchSos() {
        try {
            val dbRef = FirebaseDatabase.getInstance(DB_URL).reference
            val familyRef = dbRef.child("families").child(FAMILY_ID)
            val now = System.currentTimeMillis()

            val eventMap = HashMap<String, Any>()
            eventMap["room"] = "OUTSIDE"
            eventMap["member_name"] = "Galaxy Watch 6"
            eventMap["status"] = "EMERGENCY"
            eventMap["occupied"] = true
            eventMap["reason"] = "WATCH FALL / SOS"
            eventMap["ts_ms"] = now

            familyRef.child("events").push().setValue(eventMap)
            familyRef.child("members").child("user_1").child("status").setValue("EMERGENCY")
            alertSent = true
        } catch (_: Exception) {
        }
    }

    fun cancelWatchSos() {
        try {
            val dbRef = FirebaseDatabase.getInstance(DB_URL).reference
            dbRef.child("families").child(FAMILY_ID).child("members").child("user_1").child("status").setValue("OK")
            alertSent = false
        } catch (_: Exception) {
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF1F1E1B)),
        contentAlignment = Alignment.Center
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
            modifier = Modifier.padding(16.dp)
        ) {
            Text(
                text = if (alertSent) "СИГНАЛЪТ Е ИЗПРАТЕН" else "SafeHome Watch",
                color = if (alertSent) Color(0xFFFF6B6B) else Color(0xFFE6EFE9),
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
                textAlign = TextAlign.Center
            )
            Spacer(modifier = Modifier.height(10.dp))
            Button(
                onClick = { if (alertSent) cancelWatchSos() else sendWatchSos() },
                shape = CircleShape,
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (alertSent) Color(0xFF5E5B54) else Color(0xFFA93226)
                ),
                modifier = Modifier.size(96.dp)
            ) {
                Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text(
                        text = if (alertSent) "ОТМЕНИ" else "SOS",
                        color = Color.White,
                        fontSize = 18.sp,
                        fontWeight = FontWeight.Bold
                    )
                }
            }
        }
    }
}