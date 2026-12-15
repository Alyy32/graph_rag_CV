import { Component } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { RouterLink } from '@angular/router';

/** What the platform keeps, where, who processes it, and the sources it reuses. */
@Component({
  selector: 'app-privacy',
  imports: [MatIconModule, RouterLink],
  template: `
    <div class="page narrow">
      <header class="page-head"><div>
        <h1>Confidentialité et sources</h1>
        <p>Plateforme de démonstration d'un projet de fin d'études (Polytech Dijon). Voici ce qu'elle garde,
          où, et ce qu'elle réutilise.</p>
      </div></header>

      <section class="panel">
        <h2><mat-icon>person</mat-icon> Ce que la plateforme garde sur toi</h2>
        <ul>
          <li><strong>Ton profil</strong> : ton adresse e-mail, ton prénom si tu le donnes, ton mot de passe
            <em>haché</em> (jamais en clair). La session tient dans un cookie que les scripts du site ne peuvent pas lire.</li>
          <li><strong>Ton CV analysé (étape 1)</strong> : seulement si tu as coché « Garder mon CV dans mon profil » ;
            sinon il reste dans ton navigateur. Un PDF déposé est lu puis supprimé du serveur aussitôt.</li>
          <li><strong>Tes CV de « Mes CV »</strong> (jusqu'à 20), avec la photo si tu en ajoutes une. Ta photo de profil
            est aussi gardée dans ton profil et placée dans tes CV ; tu peux la retirer à tout moment.</li>
          <li><strong>Ta boîte mail, si tu la connectes</strong> (Gmail, Outlook ou une autre boîte) : l'accès est
            gardé <em>chiffré</em> et ne sert qu'à envoyer tes candidatures depuis ton adresse et à lire les échanges
            avec les entreprises auxquelles tu as écrit. La plateforme n'affiche que ces échanges et ne lit pas le reste
            de ta boîte. Tu peux la déconnecter à tout moment dans la Messagerie : l'accès est alors effacé.</li>
          <li><strong>Tes candidatures suivies</strong>, les entreprises déjà proposées (pour ne pas te les reproposer),
            et un journal d'activité (type d'action et date) qui sert aux statistiques de la plateforme.</li>
        </ul>
        <p>Tout cela est stocké sur le serveur de la plateforme (base MongoDB). Le graphe Neo4j ne contient
          aucune donnée d'étudiant : seulement les métiers, les compétences et les entreprises.</p>
      </section>

      <section class="panel">
        <h2><mat-icon>smart_toy</mat-icon> Qui traite tes textes</h2>
        <ul>
          <li>Pour analyser ton CV, déduire tes compétences, te conseiller, proposer des modifications de CV et
            rédiger des lettres, des extraits de ton CV et tes messages sont envoyés au modèle
            <strong>un service d'intelligence artificielle externe</strong>, par API. Évite d'y mettre des données sensibles
            (santé, numéro de sécurité sociale…).</li>
          <li>Si tu donnes ton nom GitHub, la plateforme lit tes dépôts <strong>publics</strong> par l'API de GitHub.
            La plateforme ne lit pas LinkedIn.</li>
        </ul>
      </section>

      <section class="panel">
        <h2><mat-icon>apartment</mat-icon> Les adresses des entreprises</h2>
        <p>La plateforme ne montre que des adresses qu'une entreprise <strong>publie elle-même sur son site</strong>,
          avec la page où elle l'a trouvée. Aucune adresse n'est devinée. Le site doit afficher le SIREN ou l'adresse
          de l'entreprise, et son fichier <code>robots.txt</code> est respecté. Pour chaque entreprise, la plateforme
          garde son nom, sa ville, son activité et son site ; ces informations viennent du registre public et des sites
          eux-mêmes. Une entreprise qui souhaite qu'une adresse soit retirée peut le demander à l'équipe du projet,
          et le bouton « adresse invalide » de la liste la signale aussi.</p>
      </section>

      <section class="panel">
        <h2><mat-icon>delete</mat-icon> Combien de temps, et comment tout effacer</h2>
        <p>Tes données sont gardées tant que ton compte existe. <strong>Supprimer ton compte</strong> (menu du compte)
          efface ton compte, tes CV, ta photo, tes candidatures et ton historique. Tu peux aussi modifier ou
          supprimer chaque CV à tout moment. Pour toute question sur tes données (droits d'accès, de rectification,
          d'effacement), adresse-toi à l'équipe du projet à Polytech Dijon.</p>
      </section>

      <section class="panel">
        <h2><mat-icon>source</mat-icon> Sources réutilisées</h2>
        <ul>
          <li><strong>ESCO</strong> (métiers et compétences) et la table de correspondance <strong>ESCO–NACE</strong> :
            © Union européenne, Commission européenne ; réutilisation autorisée avec mention de la source.</li>
          <li><strong>Base Sirene des entreprises et de leurs établissements</strong> et sa géolocalisation : INSEE,
            via data.gouv.fr et l'API Sirene, sous <strong>Licence Ouverte 2.0</strong> (Etalab). Seules les entreprises
            dont les données sont publiques sont utilisées ; les entrepreneurs individuels sont exclus.</li>
          <li><strong>Table NAF 2025 – NAF rév. 2</strong> : INSEE, Licence Ouverte 2.0.</li>
          <li><strong>Recherche d'entreprises</strong> (api.gouv.fr) : données publiques du registre, pour la fiche d'une entreprise.</li>
          <li><strong>Wikidata</strong> (sites officiels, entreprises à l'étranger) : données sous licence CC0.</li>
          <li>Les <strong>sites des entreprises</strong>, pour les seules adresses de candidature qu'elles y publient.</li>
        </ul>
      </section>

      <p class="small muted"><a routerLink="/profil">Retour à la plateforme</a> · dernière mise à jour : 15 décembre 2026</p>
    </div>`,
  styles: [`
    .narrow { max-width: 860px; }
    h2 { display: flex; align-items: center; gap: 8px; font: var(--mat-sys-title-medium); margin: 0 0 8px; }
    h2 mat-icon { color: var(--mat-sys-primary); }
    section { margin-bottom: var(--gap); }
    ul { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 6px; }
    code { background: var(--mat-sys-surface-container); padding: 1px 5px; border-radius: 4px; }
  `],
})
export class PrivacyPage {}
