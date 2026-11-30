#include <EEPROM.h>
#include <Servo.h>
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

Servo servoTest;

// ============================================================================
// Configuration matérielle et bornes de sécurité SG90 (Elegoo UNO R3)
// ============================================================================
const uint8_t PIN_SERVO       = 9;   // Servo principal (Slot actif)
// Broche réservée pour évolution future vers un 2e servo (CPS SR(1) + Vitale SR(2)) :
// const uint8_t PIN_SERVO_2  = 10;

const int     MIN_SAFE_ANGLE  = 10;
const int     MAX_SAFE_ANGLE  = 170;
const int     REST_ANGLE      = 90;

// Angles par défaut (compatibilité commandes héritées EXT_IN/OUT, INT_IN/OUT)
const int EXT_OUT_ANGLE = 63;
const int EXT_IN_ANGLE  = 97;
const int INT_OUT_ANGLE = 35;
const int INT_IN_ANGLE  = 115;

// Paramètres de mouvement et d'auto-detach (anti-chauffe / anti-bourdonnement)
const uint8_t       DEFAULT_STEP_DELAY_MS = 10;
const uint8_t       MAX_STEP_DELAY_MS     = 100;
const unsigned long IDLE_DETACH_MS        = 350;
const unsigned long MAX_TEAR_DELAY_MS     = 60000;
const unsigned long MIN_GLITCH_HOLD_MS    = 20;
const unsigned long MAX_GLITCH_HOLD_MS    = 10000;

// Persistance EEPROM (écriture conditionnelle via EEPROM.update uniquement sur changement)
const int     EEPROM_ADDR_MAGIC = 0;
const int     EEPROM_ADDR_VER   = 1;
const int     EEPROM_ADDR_STATE = 2;
const uint8_t EEPROM_MAGIC      = 0x42;
const uint8_t EEPROM_VERSION    = 0x01;
// Angle de repos mémorisé (SET_REST) : le servo y retourne à chaque démarrage de la carte (l'ouverture du
// port série réinitialise l'UNO R3). Marqueur propre : l'état de la carte ci-dessus reste compatible.
const int     EEPROM_ADDR_REST        = 3;
const int     EEPROM_ADDR_REST_MARKER = 4;
const uint8_t EEPROM_REST_MARKER      = 0xA5;

enum CardState : uint8_t {
  CARD_UNKNOWN  = 0,
  CARD_INSERTED = 1,
  CARD_REMOVED  = 2,
  CARD_PARTIAL  = 3
};

int           restAngle          = REST_ANGLE;  // repos courant (EEPROM, sinon REST_ANGLE)
int           angleActuel        = REST_ANGLE;
bool          servoActif         = false;
bool          enMouvement        = false;
unsigned long dernierMouvementMs = 0;
CardState     etatCarte          = CARD_UNKNOWN;

// Gestion non-bloquante d'un arrachage programmé (TEAR:<angle>:<delay_ms>)
bool          tearArme           = false;
int           tearCibleAngle     = REST_ANGLE;
unsigned long tearDeclencheMs    = 0;
unsigned long tearDebutArmeMs    = 0;

// Buffer série statique (zéro allocation dynamique / pas de String)
const size_t CMD_BUF_SIZE = 64;
char   cmdBuf[CMD_BUF_SIZE];
size_t cmdLen = 0;

const char* nomEtatCarte(CardState st) {
  switch (st) {
    case CARD_INSERTED: return "INSERTED";
    case CARD_REMOVED:  return "REMOVED";
    case CARD_PARTIAL:  return "PARTIAL";
    default:            return "UNKNOWN";
  }
}

bool parserEtatCarte(const char* s, CardState& out) {
  if (strcmp(s, "INSERTED") == 0) { out = CARD_INSERTED; return true; }
  if (strcmp(s, "REMOVED")  == 0) { out = CARD_REMOVED;  return true; }
  if (strcmp(s, "PARTIAL")  == 0) { out = CARD_PARTIAL;  return true; }
  if (strcmp(s, "UNKNOWN")  == 0) { out = CARD_UNKNOWN;  return true; }
  return false;
}

void chargerEtatEeprom() {
  if (EEPROM.read(EEPROM_ADDR_MAGIC) == EEPROM_MAGIC &&
      EEPROM.read(EEPROM_ADDR_VER) == EEPROM_VERSION) {
    uint8_t raw = EEPROM.read(EEPROM_ADDR_STATE);
    if (raw <= CARD_PARTIAL) {
      etatCarte = (CardState)raw;
      return;
    }
  }
  etatCarte = CARD_UNKNOWN;
}

void chargerRestEeprom() {
  restAngle = REST_ANGLE;
  if (EEPROM.read(EEPROM_ADDR_REST_MARKER) == EEPROM_REST_MARKER) {
    int raw = EEPROM.read(EEPROM_ADDR_REST);
    if (raw >= MIN_SAFE_ANGLE && raw <= MAX_SAFE_ANGLE) {
      restAngle = raw;
    }
  }
  angleActuel = restAngle;
}

void enregistrerRest(int angle) {
  restAngle = angle;
  EEPROM.update(EEPROM_ADDR_REST, (uint8_t)angle);
  EEPROM.update(EEPROM_ADDR_REST_MARKER, EEPROM_REST_MARKER);
}

void enregistrerEtatCarte(CardState nouvelEtat) {
  etatCarte = nouvelEtat;
  // EEPROM.update n'écrit physiquement que si la valeur diffère (préserve l'EEPROM)
  EEPROM.update(EEPROM_ADDR_MAGIC, EEPROM_MAGIC);
  EEPROM.update(EEPROM_ADDR_VER, EEPROM_VERSION);
  EEPROM.update(EEPROM_ADDR_STATE, (uint8_t)nouvelEtat);
}

void attacherSiBesoin() {
  if (!servoActif) {
    servoTest.attach(PIN_SERVO);
    servoActif = true;
  }
}

void detacherServo() {
  if (servoActif) {
    servoTest.detach();
    servoActif = false;
  }
}

unsigned long deplacerAvecVitesse(int cible, uint8_t stepDelayMs) {
  unsigned long t0 = millis();
  cible = constrain(cible, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
  if (stepDelayMs > MAX_STEP_DELAY_MS) {
    stepDelayMs = MAX_STEP_DELAY_MS;
  }

  enMouvement = true;
  attacherSiBesoin();

  if (stepDelayMs == 0 || cible == angleActuel) {
    // Mode rapide (arrachage / tear) : commande directe pleine vitesse SG90
    angleActuel = cible;
    servoTest.write(angleActuel);
  } else {
    int pas = (cible > angleActuel) ? 1 : -1;
    while (angleActuel != cible) {
      angleActuel += pas;
      servoTest.write(angleActuel);
      delay(stepDelayMs);
    }
  }

  dernierMouvementMs = millis();
  enMouvement = false;
  return dernierMouvementMs - t0;
}

void deplacerDoucement(int cible) {
  deplacerAvecVitesse(cible, DEFAULT_STEP_DELAY_MS);
}

bool parserEntierStrict(const char* s, long& valeur) {
  if (s == nullptr || *s == '\0') return false;
  const char* p = s;
  if (*p == '-' || *p == '+') p++;
  if (*p == '\0') return false;
  while (*p != '\0') {
    if (!isdigit((unsigned char)*p)) return false;
    p++;
  }
  valeur = atol(s);
  return true;
}

// Découpe une chaîne séparée par ':' en au plus maxTokens segments (in-place)
size_t decouperTokens(char* str, char** tokens, size_t maxTokens) {
  size_t count = 0;
  char* p = str;
  while (count < maxTokens) {
    tokens[count++] = p;
    char* sep = strchr(p, ':');
    if (sep == nullptr) break;
    *sep = '\0';
    p = sep + 1;
  }
  return count;
}

void imprimerStatus(const __FlashStringHelper* prefix) {
  Serial.print(prefix);
  Serial.print(F("ANGLE="));
  Serial.print(angleActuel);
  Serial.print(F(",ATTACHED="));
  Serial.print(servoActif ? 1 : 0);
  Serial.print(F(",CARD="));
  Serial.print(nomEtatCarte(etatCarte));
  Serial.print(F(",PENDING="));
  Serial.print(tearArme ? 1 : 0);
  Serial.print(F(",UPTIME_MS="));
  Serial.print(millis());
  Serial.print(F(",REST="));
  Serial.println(restAngle);
}

void executerTearMaintenant(int cible, unsigned long tDebut) {
  tearArme = false;
  deplacerAvecVitesse(cible, 0);
  enregistrerEtatCarte(CARD_REMOVED);
  unsigned long elapsed = millis() - tDebut;
  Serial.print(F("EVENT:TEAR_DONE:"));
  Serial.print(angleActuel);
  Serial.print(F(":ELAPSED_MS="));
  Serial.println(elapsed);
}

void traiterCommande(char* cmd) {
  size_t len = strlen(cmd);
  while (len > 0 && (cmd[len - 1] == '\r' || cmd[len - 1] == '\n' || cmd[len - 1] == ' ' || cmd[len - 1] == '\t')) {
    cmd[--len] = '\0';
  }
  while (*cmd == ' ' || *cmd == '\t') {
    cmd++;
  }
  if (*cmd == '\0') return;

  if (strcmp(cmd, "EXT_IN") == 0) {
    deplacerDoucement(EXT_IN_ANGLE);
    enregistrerEtatCarte(CARD_INSERTED);
    Serial.println(F("OK:EXT_IN"));
  } else if (strcmp(cmd, "EXT_OUT") == 0) {
    deplacerDoucement(EXT_OUT_ANGLE);
    enregistrerEtatCarte(CARD_REMOVED);
    Serial.println(F("OK:EXT_OUT"));
  } else if (strcmp(cmd, "INT_IN") == 0) {
    deplacerDoucement(INT_IN_ANGLE);
    enregistrerEtatCarte(CARD_INSERTED);
    Serial.println(F("OK:INT_IN"));
  } else if (strcmp(cmd, "INT_OUT") == 0) {
    deplacerDoucement(INT_OUT_ANGLE);
    enregistrerEtatCarte(CARD_REMOVED);
    Serial.println(F("OK:INT_OUT"));
  } else if (strcmp(cmd, "REST") == 0) {
    deplacerDoucement(restAngle);
    Serial.println(F("OK:REST"));
  } else if (strcmp(cmd, "DETACH") == 0) {
    detacherServo();
    Serial.println(F("OK:DETACH"));
  } else if (strcmp(cmd, "PING") == 0) {
    Serial.println(F("PONG"));
  } else if (strcmp(cmd, "STATUS") == 0) {
    imprimerStatus(F("STATUS:"));
  } else if (strcmp(cmd, "STATE") == 0) {
    imprimerStatus(F("STATE:"));
  } else if (strcmp(cmd, "ABORT") == 0) {
    bool etaitArme = tearArme;
    tearArme = false;
    Serial.print(F("OK:ABORT:CANCELLED="));
    Serial.println(etaitArme ? 1 : 0);
  } else if (strcmp(cmd, "RESET_STATE") == 0) {
    tearArme = false;
    enregistrerEtatCarte(CARD_UNKNOWN);
    Serial.println(F("OK:RESET_STATE:UNKNOWN"));
  } else if (strncmp(cmd, "SET_STATE:", 10) == 0) {
    CardState st = CARD_UNKNOWN;
    if (!parserEtatCarte(cmd + 10, st)) {
      Serial.println(F("ERR:ETAT_INVALIDE"));
      return;
    }
    enregistrerEtatCarte(st);
    Serial.print(F("OK:STATE:"));
    Serial.println(nomEtatCarte(etatCarte));
  } else if (strncmp(cmd, "SET_REST:", 9) == 0) {
    long ang = 0;
    if (!parserEntierStrict(cmd + 9, ang) || ang < MIN_SAFE_ANGLE || ang > MAX_SAFE_ANGLE) {
      Serial.println(F("ERR:ANGLE_INVALIDE"));
      return;
    }
    enregistrerRest((int)ang);
    Serial.print(F("OK:SET_REST:"));
    Serial.println(restAngle);
  } else if (strncmp(cmd, "ANGLE:", 6) == 0) {
    long cible = 0;
    if (!parserEntierStrict(cmd + 6, cible)) {
      Serial.println(F("ERR:ANGLE_INVALIDE"));
      return;
    }
    int safe = constrain((int)cible, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
    deplacerDoucement(safe);
    Serial.print(F("OK:ANGLE:"));
    Serial.println(safe);
  } else if (strncmp(cmd, "MOVE:", 5) == 0) {
    // MOVE:<angle>:<step_ms>
    char* toks[3];
    size_t n = decouperTokens(cmd + 5, toks, 3);
    long cible = 0;
    long stepMs = DEFAULT_STEP_DELAY_MS;
    if (n < 1 || !parserEntierStrict(toks[0], cible)) {
      Serial.println(F("ERR:MOVE_INVALIDE"));
      return;
    }
    if (n >= 2 && !parserEntierStrict(toks[1], stepMs)) {
      Serial.println(F("ERR:MOVE_INVALIDE"));
      return;
    }
    if (stepMs < 0) stepMs = 0;
    if (stepMs > MAX_STEP_DELAY_MS) stepMs = MAX_STEP_DELAY_MS;
    int safe = constrain((int)cible, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
    unsigned long elapsed = deplacerAvecVitesse(safe, (uint8_t)stepMs);
    Serial.print(F("OK:MOVE:"));
    Serial.print(safe);
    Serial.print(F(":ELAPSED_MS="));
    Serial.println(elapsed);
  } else if (strncmp(cmd, "TEAR:", 5) == 0) {
    // TEAR:<angle>[:<delay_ms>]
    char* toks[3];
    size_t n = decouperTokens(cmd + 5, toks, 3);
    long cible = 0;
    long delayMs = 0;
    if (n < 1 || !parserEntierStrict(toks[0], cible)) {
      Serial.println(F("ERR:TEAR_INVALIDE"));
      return;
    }
    if (n >= 2 && !parserEntierStrict(toks[1], delayMs)) {
      Serial.println(F("ERR:TEAR_INVALIDE"));
      return;
    }
    if (delayMs < 0 || (unsigned long)delayMs > MAX_TEAR_DELAY_MS) {
      Serial.println(F("ERR:TEAR_DELAY_INVALIDE"));
      return;
    }
    int safe = constrain((int)cible, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
    if (delayMs == 0) {
      tearArme = false;
      unsigned long elapsed = deplacerAvecVitesse(safe, 0);
      enregistrerEtatCarte(CARD_REMOVED);
      Serial.print(F("OK:TEAR:"));
      Serial.print(safe);
      Serial.print(F(":ELAPSED_MS="));
      Serial.println(elapsed);
    } else {
      tearCibleAngle = safe;
      tearDebutArmeMs = millis();
      tearDeclencheMs = tearDebutArmeMs + (unsigned long)delayMs;
      tearArme = true;
      Serial.print(F("OK:TEAR_ARMED:"));
      Serial.print(safe);
      Serial.print(F(":"));
      Serial.println(delayMs);
    }
  } else if (strncmp(cmd, "GLITCH:", 7) == 0) {
    // GLITCH:<out_angle>:<hold_ms>:<in_angle>[:<rest_angle>]
    char* toks[5];
    size_t n = decouperTokens(cmd + 7, toks, 5);
    long outAng = 0, holdMs = 0, inAng = 0, restAng = restAngle;
    if (n < 3 ||
        !parserEntierStrict(toks[0], outAng) ||
        !parserEntierStrict(toks[1], holdMs) ||
        !parserEntierStrict(toks[2], inAng)) {
      Serial.println(F("ERR:GLITCH_INVALIDE"));
      return;
    }
    if (n >= 4 && !parserEntierStrict(toks[3], restAng)) {
      Serial.println(F("ERR:GLITCH_INVALIDE"));
      return;
    }
    if (holdMs < (long)MIN_GLITCH_HOLD_MS) holdMs = (long)MIN_GLITCH_HOLD_MS;
    if (holdMs > (long)MAX_GLITCH_HOLD_MS) holdMs = (long)MAX_GLITCH_HOLD_MS;

    int safeOut  = constrain((int)outAng, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
    int safeIn   = constrain((int)inAng, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);
    int safeRest = constrain((int)restAng, MIN_SAFE_ANGLE, MAX_SAFE_ANGLE);

    tearArme = false;
    unsigned long t0 = millis();
    deplacerAvecVitesse(safeOut, 0);
    enregistrerEtatCarte(CARD_REMOVED);
    delay((unsigned long)holdMs);

    deplacerAvecVitesse(safeIn, DEFAULT_STEP_DELAY_MS);
    delay(150);
    deplacerAvecVitesse(safeRest, DEFAULT_STEP_DELAY_MS);
    enregistrerEtatCarte(CARD_INSERTED);

    unsigned long elapsed = millis() - t0;
    Serial.print(F("OK:GLITCH:"));
    Serial.print(safeOut);
    Serial.print(F(":"));
    Serial.print(safeIn);
    Serial.print(F(":ELAPSED_MS="));
    Serial.println(elapsed);
  } else {
    Serial.println(F("ERR:COMMANDE_INCONNUE"));
  }
}

void setup() {
  chargerEtatEeprom();
  chargerRestEeprom();

  Serial.begin(9600);
  attacherSiBesoin();
  servoTest.write(restAngle);
  angleActuel = restAngle;
  dernierMouvementMs = millis();

  Serial.print(F("PRET (1 SERVO, CARD="));
  Serial.print(nomEtatCarte(etatCarte));
  Serial.println(F("). Commandes: ANGLE, MOVE, TEAR, GLITCH, ABORT, REST, SET_REST, DETACH, STATUS, STATE, SET_STATE, RESET_STATE, PING"));
}

void loop() {
  // Lecture série non-bloquante dans buffer fixe
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n') {
      cmdBuf[cmdLen] = '\0';
      traiterCommande(cmdBuf);
      cmdLen = 0;
    } else if (c != '\r') {
      if (cmdLen < CMD_BUF_SIZE - 1) {
        cmdBuf[cmdLen++] = c;
      } else {
        cmdLen = 0;
        Serial.println(F("ERR:COMMANDE_TROP_LONGUE"));
      }
    }
  }

  // Déclenchement d'un arrachage programmé (précision milliseconde, annulable par ABORT)
  if (tearArme && (long)(millis() - tearDeclencheMs) >= 0) {
    executerTearMaintenant(tearCibleAngle, tearDebutArmeMs);
  }

  // Détachement automatique après inactivité pour éviter chauffe et bourdonnement
  if (servoActif && !enMouvement && (millis() - dernierMouvementMs >= IDLE_DETACH_MS)) {
    detacherServo();
  }
}
