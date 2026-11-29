package com.example.myapplication

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale

private const val WEATHER_API_KEY = "f9fba20eb08a10db2124939050f7b439"

data class WeatherResult(
    val condition: String,
    val description: String,
    val tempCelsius: Double
)

@Suppress("MissingPermission")
fun getDeviceCoordinates(context: Context): Pair<Double, Double> {
    try {
        val hasFine = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (hasFine || hasCoarse) {
            val lm = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
            val providers = lm.getProviders(true)
            var bestLocation: Location? = null
            for (provider in providers) {
                val loc = lm.getLastKnownLocation(provider) ?: continue
                if (bestLocation == null || loc.accuracy < bestLocation.accuracy) {
                    bestLocation = loc
                }
            }
            if (bestLocation != null) {
                return Pair(bestLocation.latitude, bestLocation.longitude)
            }
        }
    } catch (_: Exception) {
    }
    // Координати по подразбиране за Бургас
    return Pair(42.5048, 27.4626)
}

suspend fun fetchAddressFromCoordinates(context: Context, lat: Double, lon: Double): String {
    return withContext(Dispatchers.IO) {
        try {
            val geocoder = Geocoder(context, Locale("bg", "BG"))
            @Suppress("DEPRECATION")
            val addresses = geocoder.getFromLocation(lat, lon, 1)
            if (!addresses.isNullOrEmpty()) {
                val addr = addresses.first()
                val city = addr.locality ?: addr.subAdminArea ?: ""
                val street = addr.thoroughfare ?: ""
                val number = addr.subThoroughfare ?: ""
                val full = listOf(city, "$street $number".trim()).filter { it.isNotBlank() }.joinToString(", ")
                if (full.isNotBlank()) return@withContext full
            }
        } catch (_: Exception) {
        }
        "Бургас (${String.format(Locale.US, "%.4f", lat)}, ${String.format(Locale.US, "%.4f", lon)})"
    }
}

suspend fun fetchLiveWeather(lat: Double, lon: Double): WeatherResult {
    return withContext(Dispatchers.IO) {
        try {
            val urlStr = "https://openweathermap.org"
            val connection = URL(urlStr).openConnection() as HttpURLConnection
            connection.connectTimeout = 5000
            connection.readTimeout = 5000

            val code = connection.responseCode
            if (code != 200) {
                return@withContext WeatherResult(
                    condition = "normal",
                    description = if (code == 401) "API ключът все още се активира (401)" else "Грешка от сървъра ($code)",
                    tempCelsius = 15.0
                )
            }

            val jsonText = connection.inputStream.bufferedReader().use { it.readText() }
            val json = JSONObject(jsonText)
            val main = json.getJSONObject("main")
            val temp = main.getDouble("temp")
            val weatherArr = json.getJSONArray("weather")
            val desc = if (weatherArr.length() > 0) {
                weatherArr.getJSONObject(0).getString("description").replaceFirstChar { it.uppercase() }
            } else {
                ""
            }

            val cond = when {
                temp <= 1.0 -> "ice"
                temp >= 30.0 -> "heat"
                else -> "normal"
            }

            val fullText = when (cond) {
                "ice" -> "${temp.toInt()}°C ($desc) — Заледено, повишен риск от падане"
                "heat" -> "${temp.toInt()}°C ($desc) — Много горещо навън"
                else -> "${temp.toInt()}°C ($desc) — Нормални условия"
            }
            WeatherResult(condition = cond, description = fullText, tempCelsius = temp)
        } catch (_: Exception) {
            WeatherResult(
                condition = "normal",
                description = "Няма връзка с интернет",
                tempCelsius = 15.0
            )
        }
    }
}