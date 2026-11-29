#include <Servo.h>

Servo servoTest;

const int PIN_SERVO = 9;
const int PIN_VRX   = A0;
const int PIN_SW    = 2;

int angleActuel = 90;       // Position de départ au neutre
int dernierAngleAffiche = 90;

void setup() {
  Serial.begin(9600);
  pinMode(PIN_SW, INPUT_PULLUP);

  servoTest.attach(PIN_SERVO);
  servoTest.write(angleActuel);

  Serial.println("=== MODE CALIBRATION JOYSTICK ===");
  Serial.println("Bouge le stick (axe X) pour deplacer la carte.");
  Serial.println("Appuie sur le stick (clic) pour revenir a 90 degres.");
  Serial.print("Angle initial : ");
  Serial.println(angleActuel);
}

void loop() {
  int valX = analogRead(PIN_VRX); // Valeur entre 0 et 1023 (centre ~512)

  // Zone morte élargie autour du centre (380 à 640) pour éviter toute dérive au repos
  // Déplacement fin : 1 degré par pas avec délai progressif (plus lent = plus précis)
  if (valX < 380) {
    int pauseMs = map(valX, 380, 0, 100, 35);
    angleActuel = constrain(angleActuel - 1, 0, 180);
    servoTest.write(angleActuel);
    delay(pauseMs);
  }
  else if (valX > 640) {
    int pauseMs = map(valX, 640, 1023, 100, 35);
    angleActuel = constrain(angleActuel + 1, 0, 180);
    servoTest.write(angleActuel);
    delay(pauseMs);
  }

  // Affiche l'angle dans le Moniteur Série dès qu'il change
  if (angleActuel != dernierAngleAffiche) {
    Serial.print("Angle actuel : ");
    Serial.print(angleActuel);
    Serial.println(" deg");
    dernierAngleAffiche = angleActuel;
  }

  // Clic sur le bouton du stick -> retour au neutre (90°)
  if (digitalRead(PIN_SW) == LOW) {
    angleActuel = 90;
    servoTest.write(angleActuel);
    Serial.println("-> Retour au neutre : 90 deg");
    delay(300); // Anti-rebond
  }
}
