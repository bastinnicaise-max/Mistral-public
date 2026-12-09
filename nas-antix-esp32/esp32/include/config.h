#pragma once

// ============================================================
// Configuration du contrôleur d'alimentation NAS (ESP32-S3)
// Modifier les valeurs ci-dessous AVANT de compiler.
// (Le portail de configuration permet aussi de tout changer
//  sans recompiler : il écrase ces valeurs dans la NVS.)
// ============================================================

// --- WiFi ---
#define DEFAULT_WIFI_SSID   "MonReseau"
#define DEFAULT_WIFI_PASS   "MotDePasseWiFi"

// --- Serveur NAS sur le PC (antiX) ---
#define DEFAULT_PC_URL      "http://192.168.1.60:8000"   // envoyé automatiquement par le PC (provisionnement)
#define DEFAULT_PC_TOKEN    "change-moi-jeton-secret"    // jeton d'usine : le PC le remplace au provisionnement
#define DEFAULT_ADMIN_PASS  "admin-esp32"                // = mot de passe admin NAS (identique partout)

// --- Réseau statique de l'ESP32 ---
#define DEFAULT_ESP_IP      "192.168.1.4"   // adresse fixe de l'ESP32 (configurée aussi côté serveur)
#define DEFAULT_ESP_GW      "192.168.1.1"   // passerelle (= la box)
#define DEFAULT_ESP_SN      "255.255.255.0" // masque

// --- Relais (module 5 V, contact sec sur les pins PWR_SW de la carte mère) ---
#define RELAY_PIN           5        // GPIO sûr sur ESP32-S3 (éviter 0,3,19,20,26-32,35-37,45,46)
#define RELAY_ACTIVE_LOW    1        // 1 = module relais déclenché à l'état BAS (cas le plus courant)

// --- Simulation du bouton power ---
#define PRESS_MS            600      // appui court = démarrage
#define HOLD_MS             6000     // appui maintenu = arrêt forcé (PC bloqué)

// --- LED intégrée de la DevKitC-1 ---
#define LED_PIN             48

// --- Surveillance du PC ---
#define PC_POLL_MS          5000     // "checker toutes les 5 secondes"
#define BOOT_WAIT_1_MIN     10       // 1er délai d'attente après appui (minutes)
#define BOOT_WAIT_2_MIN     5        // 2e délai après un second appui (minutes)

// --- Réveil matinal pour les tâches en attente ---
#define DEFAULT_WAKE_HOUR   7
#define DEFAULT_WAKE_MIN    0

// --- Fuseau horaire (Paris) ---
#define TZ_INFO             "CET-1CEST,M3.5.0,M10.5.0/3"

// --- Portail d'accès (page de l'ESP32) ---
#define ADMIN_PASSWORD      DEFAULT_ADMIN_PASS   // demandé pour l'arrêt forcé
