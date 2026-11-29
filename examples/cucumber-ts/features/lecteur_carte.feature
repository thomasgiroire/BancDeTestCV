# language: fr
Fonctionnalité: Lecture et retrait physique de la carte Vitale sur le lecteur bi-fente
  En tant qu'automate du banc de test
  Je veux piloter physiquement l'insertion et le retrait de la carte via banc-cv
  Afin de tester de bout en bout les réactions du logiciel métier face aux événements lecteur

  Contexte:
    Étant donné que la carte est retirée de la fente 2 du lecteur

  Scénario: Détection d'insertion puis de retrait d'une carte Vitale
    Quand j'insère physiquement la carte dans la fente 2 du lecteur
    Alors la carte de la fente 2 est détectée lisible avec un ATR non vide
    Quand je retire physiquement la carte de la fente 2 du lecteur
    Alors la carte n'est plus présente dans la fente 2 du lecteur
