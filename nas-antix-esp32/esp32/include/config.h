#pragma once

// ============================================================
// Configuration du contrôleur d'alimentation NAS (ESP32-S3)
// NORMALEMENT, RIEN À MODIFIER ICI : le portail de configuration
// (« NAS-Power ») enregistre le vrai WiFi et le vrai mot de passe
// admin dans la mémoire de l'ESP32, sans recompiler.
// Ces valeurs ne sont que des valeurs d'usine.
// ============================================================

// --- WiFi (valeurs d'usine, écrasées par le portail) ---
#define DEFAULT_WIFI_SSID   "MonReseau"
#define DEFAULT_WIFI_PASS   "MotDePasseWiFi"

// --- Serveur NAS sur le PC (antiX) ---
#define DEFAULT_PC_URL      "http://192.168.1.60:8000"   // envoyé automatiquement par le PC (provisionnement)
#define DEFAULT_PC_TOKEN    "change-moi-jeton-secret"    // jeton d'usine : le PC le remplace au provisionnement
#define DEFAULT_ADMIN_PASS  "admin-esp32"                // = mot de passe admin NAS (identique partout)

// --- Réseau de l'ESP32 ---
// IP statique OPTIONNELLE : laissez vide (recommandé) = adresse automatique
// (DHCP) + annonce du nom « nas-power.local » (mDNS) au serveur. Rien à
// connaître : ni l'adresse de la box, ni une IP libre à choisir.
#define DEFAULT_ESP_IP      ""
#define DEFAULT_ESP_GW      ""   // passerelle (la box) — requis seulement si IP statique
#define DEFAULT_ESP_SN      ""   // masque — requis seulement si IP statique

// --- Relais (module 5 V, contact sec sur les pins PWR_SW de la carte mère) ---
#define RELAY_PIN           5        // GPIO sûr sur ESP32-S3 (éviter 0,3,19,20,26-32,35-37,45,46)
#define RELAY_ACTIVE_LOW    0        // 0 = module relais déclenché à l'état HAUT (IN HIGH = contact
                                     //     fermé COM-NO). Repos = IN LOW : au repos OU pendant un
                                     //     flash/reset (broche flottante), le relais reste RELÂCHÉ.
                                     //     Câblez le bouton power sur **NO** et ajoutez une
                                     //     résistance 10 kΩ entre IN et GND (tire IN vers LOW
                                     //     pendant que la carte est en reset : aucun appui
                                     //     parasite au boot ni pendant le flashage).

// --- Simulation du bouton power ---
#define PRESS_MS            600      // appui court = démarrage
#define HOLD_MS             6000     // appui maintenu = arrêt forcé (PC bloqué)

// --- LED intégrée de la DevKitC-1 ---
#define LED_PIN             48

// --- Surveillance du PC ---
#define PC_POLL_MS          5000     // "checker toutes les 5 secondes"
#define BOOT_WAIT_1_MIN     10       // attente de référence SANS historique (minutes) :
                                     // l'ESP32 apprend la durée réelle des démarrages
                                     // (moyenne des 3 derniers + 1 min de marge, bornée
                                     // 3-30 min) et l'utilise pour CHAQUE essai ; la
                                     // page affiche le chrono MM:SS / MM:SS en direct.

// --- Réveil matinal pour les tâches en attente ---
#define DEFAULT_WAKE_HOUR   7
#define DEFAULT_WAKE_MIN    0

// --- Fuseau horaire (Paris) ---
#define TZ_INFO             "CET-1CEST,M3.5.0,M10.5.0/3"

// --- Portail d'accès (page de l'ESP32) ---
#define ADMIN_PASSWORD      DEFAULT_ADMIN_PASS   // demandé pour l'arrêt forcé
