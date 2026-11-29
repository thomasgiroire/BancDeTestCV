# language: fr
Fonctionnalité: Lecture et retrait physique de la carte Vitale sur le lecteur bi-fente
  En tant qu'automate du banc de test
  Je veux piloter physiquement l'insertion et le retrait de la carte via Banc-CV
  Afin de tester de bout en bout les réactions du logiciel métier face aux événements du lecteur

  Contexte:
    Étant donné que la carte est retirée de la fente 2 du lecteur

  Scénario: Détection d'insertion puis de retrait d'une carte Vitale
    Quand je lance la lecture de la carte Vitale dans le logiciel
    Et j'insère physiquement la carte dans la fente 2 du lecteur
    Et que la carte de la fente 2 est détectée lisible
    Alors le logiciel lit la carte
    Quand je retire physiquement la carte de la fente 2 du lecteur
    Alors le logiciel détecte la carte retirée et n'a pas pu finir de lire
