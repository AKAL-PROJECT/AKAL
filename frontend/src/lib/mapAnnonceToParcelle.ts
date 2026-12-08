// Mapping DTO API (forme brute renvoyée par Django REST Framework) → type
// front `Parcelle` (types/parcelle.ts).
//
// DTOs alignés sur AKAL_Contrat_Donnees_v1.2.md §4.4. La liste et le détail
// renvoient des formes différentes ("sous-ensemble allégé" pour la liste,
// cf. §4.4) — d'où deux DTO et deux mappers distincts.
//
// `type_culture` a été retiré du contrat en v1.2 (changement cassant,
// gouvernance §7) : jamais migré en enum fiable côté back, et le front avait
// de toute façon déjà tranché de ne pas l'exposer en UI.

import type {
  AccesEau,
  AnnonceProprietaire,
  Parcelle,
  StatutAnnonce,
  StatutFoncier,
  Topographie,
} from "@/types/parcelle";
import type { SourceAnnonce } from "@/lib/annonce-source";

type RegionDTO = {
  code: string;
  nom: string;
};

type LocalisationListDTO = {
  latitude: number;
  longitude: number;
};

type LocalisationDetailDTO = LocalisationListDTO & {
  adresse_approximative: string;
};

type ParcelleListDTO = {
  id: string;
  surface_ha: number;
  statut_foncier: StatutFoncier;
  acces_eau: AccesEau;
  topographie?: Topographie | null;
  region: RegionDTO | null;
  localisation: LocalisationListDTO;
};

type ParcelleDetailDTO = Omit<ParcelleListDTO, "localisation"> & {
  localisation: LocalisationDetailDTO;
  metadata?: Record<string, unknown>;
  // Déjà envoyés par ParcelleDetailSerializer, jusque-là jamais mappés côté
  // front (P2-01 : besoin d'identification réelle pour le Passeport
  // Agronomique). Optionnels ici (pas seulement nullable) : la fixture de
  // test mapAnnonceToParcelle.test.ts est un JSON verbatim du contrat
  // v1.2 §4.4, gelé — absent de ce contrat d'origine, jamais retouché pour
  // matcher un ajout ultérieur au serializer réel. `contour` volontairement
  // absent d'ici : la fiche publique ne l'expose pas (confidentialité, cf.
  // types/parcelle.ts) — n'existe donc pas dans ce DTO, jamais à ajouter
  // sans une décision explicite qui changerait ce choix côté back.
  province?: string | null;
  commune?: string | null;
};

export type AnnonceListDTO = {
  id: string;
  slug: string;
  titre: string;
  prix_mad: number;
  statut: StatutAnnonce;
  source?: SourceAnnonce; // optionnel : absent de la fixture contrat v1.2 figée
  parcelle: ParcelleListDTO;
  photo_principale: string | null;
  created_at: string;
  // Uniquement sur GET /api/annonces/mes-annonces/ (MesAnnoncesSerializer) —
  // total cumulé des vues de la fiche. Absent du catalogue public.
  nb_vues?: number;
  motif_rejet?: string; // mes-annonces uniquement
  // Démonstration fictive (2026-12-08) — optionnels : absents de la fixture contrat.
  demonstration?: boolean;
  localisation_fictive?: boolean;
  epingle?: boolean;
};

export type PhotoDTO = {
  id: string;
  url: string;
  ordre: number;
};

export type AnnonceDetailDTO = {
  id: string;
  slug: string;
  titre: string;
  description: string;
  prix_mad: number;
  statut: StatutAnnonce;
  date_publication: string | null;
  parcelle: ParcelleDetailDTO;
  photos: PhotoDTO[]; // toujours triées par ordre croissant, [] si vide
  proprietaire: { id: string; telephone_masque: string | null }; // anonymisé - RGPD/loi 09-08, §4.5
  // Booléen : le vendeur a-t-il un numéro exploitable ? Le lien wa.me lui-même
  // (qui contient le numéro) s'obtient via GET /api/annonces/<id>/whatsapp/,
  // authentifié — jamais dans ce DTO public (hardening 2026-08-30). Optionnel
  // (pas seulement nullable) : la fixture de test mapAnnonceToParcelle.test.ts
  // en tient compte.
  whatsapp_disponible?: boolean;
  // L'emplacement exact est-il masqué ? Si true, la localisation renvoyée ici
  // est déjà floutée côté serveur pour un lecteur non-propriétaire.
  loc_confidentielle?: boolean;
  source?: SourceAnnonce; // optionnel : absent de la fixture contrat v1.2 figée
  source_url?: string | null; // renseigné pour une source externe (lien annonce d'origine)
  demonstration?: boolean;
  localisation_fictive?: boolean;
  epingle?: boolean;
  rapport_agriscore_disponible?: boolean;
  created_at: string;
  updated_at: string;
};

const UNE_SEMAINE_MS = 7 * 24 * 60 * 60 * 1000;

// "Nouveau" si créée il y a moins d'une semaine — calculé front, jamais
// renvoyé par le back. Basé sur created_at (toujours présent), pas
// date_publication (absent en liste, cf. §4.4).
function calculerBadge(createdAt: string): string | null {
  const cree = new Date(createdAt).getTime();
  if (Number.isNaN(cree)) return null;
  return Date.now() - cree < UNE_SEMAINE_MS ? "Nouveau" : null;
}

function calculerPrixM2(prix: number, surfaceHa: number): number {
  // Valeur BRUTE, non arrondie (audit final du 20/08, P4) — l'arrondi
  // vivait ici avant et produisait un 0 trompeur pour tout prix réel
  // inférieur à 0,5 MAD/m² une fois affiché. L'arrondi (et le "< 1 MAD/m²"
  // en dessous) est désormais la responsabilité de l'affichage
  // (formatPrixM2, lib/format.ts), jamais de ce calcul — ComparateurScreen
  // compare aussi cette valeur brute pour désigner la "meilleure" offre
  // (meilleure: "min"), qu'un arrondi prématuré aurait pu fausser entre deux
  // parcelles très proches sous 1 MAD/m².
  const surfaceM2 = surfaceHa * 10_000;
  return surfaceM2 > 0 ? prix / surfaceM2 : 0;
}

// Réponse de GET /api/annonces/ (un élément de `results[]`).
export function mapAnnonceToParcelle(dto: AnnonceListDTO): Parcelle {
  return {
    id: dto.id,
    slug: dto.slug,
    titre: dto.titre,
    description: "", // non exposé en liste (allégé)
    // Number(...) : blindage contre une régression de COERCE_DECIMAL_TO_STRING
    // côté DRF (qui sérialise les DecimalField en string par défaut) — coût
    // nul, rend le mapper tolérant même si le contrat numérique est rompu.
    prix: Number(dto.prix_mad),
    prixM2: calculerPrixM2(Number(dto.prix_mad), Number(dto.parcelle.surface_ha)),
    statut: dto.statut,
    datePublication: null, // absent en liste — voir createdAt
    createdAt: dto.created_at,
    badge: calculerBadge(dto.created_at),
    parcelle: {
      id: dto.parcelle.id, // UUID Parcelle — pour /api/parcelles/<id>/passeport/
      surface: Number(dto.parcelle.surface_ha),
      statutFoncier: dto.parcelle.statut_foncier,
      accesEau: dto.parcelle.acces_eau,
      topographie: dto.parcelle.topographie ?? null,
      latitude: dto.parcelle.localisation.latitude,
      longitude: dto.parcelle.localisation.longitude,
      // `region` est typé nullable côté DTO (RegionDTO | null — reflète
      // get_region(), un SerializerMethodField qui peut techniquement
      // renvoyer null) mais garanti non-null en pratique pour toute annonce
      // en_ligne : get_region() ne renvoie null que si ni commune_geom ni le
      // commune legacy ne résolvent, un cas qu'Annonce.can_publish() /
      // Parcelle.is_geolocated() rendent impossible pour une annonce
      // en_ligne (vérifié empiriquement, cf. types/parcelle.ts et le
      // rapport d'audit du 2026-08-15 — 0/147 annonces en_ligne concernées).
      // Assertion non-null délibérée : un vrai null ici trahirait un bug
      // backend à corriger, pas un état normal à absorber en silence.
      regionCode: dto.parcelle.region?.code ?? "", // region peut être null côté API
      regionNom: dto.parcelle.region?.nom ?? "",
      province: null, // absent en liste (ParcelleListSerializer)
      commune: null, // absent en liste
      adresseApproximative: null, // absent en liste
      contour: null, // jamais exposé publiquement, cf. types/parcelle.ts
    },
    source: dto.source,
    photoPrincipale: dto.photo_principale,
    photos: [],
    ...(dto.demonstration ? { demonstration: true, epingle: !!dto.epingle } : {}),
  };
}

// Réponse de GET /api/annonces/mes-annonces/ (dashboard propriétaire).
// Ne lit jamais dto.parcelle.region ni dto.parcelle.localisation — tous deux
// null tant que l'annonce (brouillon compris) n'a pas été localisée, cf.
// AnnonceProprietaire.
export function mapAnnonceToAnnonceProprietaire(dto: AnnonceListDTO): AnnonceProprietaire {
  return {
    id: dto.id,
    slug: dto.slug,
    titre: dto.titre,
    prix: Number(dto.prix_mad),
    statut: dto.statut,
    surface: Number(dto.parcelle.surface_ha),
    createdAt: dto.created_at,
    photoPrincipale: dto.photo_principale,
    nbVues: dto.nb_vues ?? 0,
    motifRejet: dto.motif_rejet ?? "",
  };
}

// Réponse de GET /api/annonces/<slug>/.
export function mapAnnonceDetailToParcelle(dto: AnnonceDetailDTO): Parcelle {
  return {
    id: dto.id,
    slug: dto.slug,
    titre: dto.titre,
    description: dto.description,
    // Number(...) : blindage contre une régression de COERCE_DECIMAL_TO_STRING
    // côté DRF (qui sérialise les DecimalField en string par défaut) — coût
    // nul, rend le mapper tolérant même si le contrat numérique est rompu.
    prix: Number(dto.prix_mad),
    prixM2: calculerPrixM2(Number(dto.prix_mad), Number(dto.parcelle.surface_ha)),
    statut: dto.statut,
    datePublication: dto.date_publication,
    createdAt: dto.created_at,
    badge: calculerBadge(dto.created_at),
    parcelle: {
      id: dto.parcelle.id, // UUID Parcelle — pour /api/parcelles/<id>/passeport/
      surface: Number(dto.parcelle.surface_ha),
      statutFoncier: dto.parcelle.statut_foncier,
      accesEau: dto.parcelle.acces_eau,
      topographie: dto.parcelle.topographie ?? null,
      latitude: dto.parcelle.localisation.latitude,
      longitude: dto.parcelle.localisation.longitude,
      // Même raisonnement que mapAnnonceToParcelle() ci-dessus.
      regionCode: dto.parcelle.region?.code ?? "", // region peut être null côté API
      regionNom: dto.parcelle.region?.nom ?? "",
      province: dto.parcelle.province ?? null,
      commune: dto.parcelle.commune ?? null,
      adresseApproximative: dto.parcelle.localisation.adresse_approximative,
      contour: null, // jamais exposé publiquement, cf. types/parcelle.ts
    },
    source: dto.source,
    sourceUrl: dto.source_url ?? null,
    // photos toujours triées par ordre croissant côté API (§4.4) ; ordre 0 = principale.
    photoPrincipale: dto.photos[0]?.url ?? null,
    photos: dto.photos.map((p) => p.url),
    proprietaire: {
      id: dto.proprietaire.id,
      telephoneMasque: dto.proprietaire.telephone_masque,
    },
    whatsappDisponible: dto.whatsapp_disponible ?? false,
    locConfidentielle: dto.loc_confidentielle ?? false,
    ...(dto.demonstration
      ? {
          demonstration: true,
          epingle: !!dto.epingle,
          rapportAgriScoreDisponible: !!dto.rapport_agriscore_disponible,
        }
      : {}),
  };
}
