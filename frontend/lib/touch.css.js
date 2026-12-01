/**
 * Règles communes à toutes les pages pour les écrans tactiles (téléphones et tablettes, iOS et Android).
 * Injectées à la fin de chaque feuille de style de page : `${TOUCH_CSS}`.
 *
 *  - iOS zoome automatiquement sur un champ dont la police fait moins de 16 px : on impose 16 px.
 *  - Cibles tactiles : 40 px minimum (Apple recommande 44, Android 48) sur les boutons compacts.
 *  - Focus clavier visible, pas de surbrillance bleue au tap, défilement horizontal fluide.
 *  - Hauteurs d'écran : dvh (barre d'adresse mobile) avec repli vh pour les anciens navigateurs.
 */
export const TOUCH_CSS = `
  *{-webkit-tap-highlight-color:transparent;}
  :focus-visible{outline:2px solid #FF6B2C;outline-offset:2px;}
  img{max-width:100%;}
  @media(pointer:coarse){
    input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]),select,textarea{font-size:16px!important;}
    .filter-chip,.pill-btn,.mini-tab,.advance-btn,.btn-primary,.btn-secondary,.type-btn,.cuisine-chip,.cat-tab,.rc-edit-btn,.topbar-state,.alert-pill,.staff-btn,.confirm-home-btn,.order-pill{min-height:40px;}
    .icon-btn,.icon-btn-sm,.act-btn,.ci-delete-btn,.pwd-toggle,.photo-thumb-x,.photo-thumb-cover,.nav-icon-btn,.back-btn,.back-btn-white,.pub-back-btn,.icon-btn-top,.notif-close{min-width:40px!important;min-height:40px!important;}
    .qty-ctrl button,.ci-qty-ctrl button,.counter-item button,.cq-btn{min-width:40px;min-height:40px;}
    .link-btn,.btn-link{padding:10px 4px;display:inline-block;}
    .pin-key{min-height:52px;}
    .search-input-wrap button{min-width:36px;min-height:36px;}
    .avail-btn,.reorder-btn{min-height:36px;}
    input[type=checkbox],input[type=radio]{width:22px!important;height:22px!important;}
    .bare-input,.search-bar input,.search-input-wrap input{min-height:36px;}             /* champ sans bordure dans un cadre : toute la hauteur du cadre répond au doigt */
  }
  @media(max-width:380px) and (pointer:coarse){
    .icon-btn-sm,.act-btn{min-width:36px!important;min-height:36px!important;}
  }
  @media(max-width:900px){
    .table-wrap,.tbl-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;}
  }
  @media(max-width:900px){
    .sidebar,.sidebar.collapsed{overflow:hidden;}
    .sb-nav{min-width:0;}
    .sb-nav .sb-item{min-width:0;overflow:hidden;}
  }
  @media(max-width:360px){
    .form-3col,.form-2col{grid-template-columns:1fr!important;}     /* deux champs heure ne tiennent pas côte à côte sur 320 px */
  }
  @media(max-width:600px){
    .form-3col>div,.form-2col>div{min-width:0;}
    input[type=time],input[type=date]{min-width:0;max-width:100%;}
    .tbl,.table-wrap table{min-width:560px;}                 /* les tableaux défilent au lieu de s'écraser */
    .toast-fixed{left:12px;right:12px;max-width:none;}
  }
  @media(max-height:520px) and (orientation:landscape){
    .login-wrap{align-items:flex-start;padding-top:12px;}
  }
  /* overflow-x:hidden posé à la fois sur html et body fait de body un conteneur de défilement : les blocs
     position:sticky (menu latéral, barre du haut) partaient alors avec la page. clip rogne sans créer ce conteneur
     (les navigateurs qui ne connaissent pas clip gardent hidden). */
  body{overflow-x:clip;}
  /* Menu latéral (tablette paysage, ordinateur) : hauteur réelle de l'écran — 100vh dépasse sur iPad, surtout en
     application installée, et coupait le bas du menu (Déconnexion) —, défilement interne si l'écran est bas. */
  @media(min-width:901px){
    .sidebar{min-height:0;height:100vh;height:100dvh;overflow-x:hidden;overflow-y:auto;scrollbar-width:none;}
    .sidebar::-webkit-scrollbar{display:none;}
    .sb-logo{padding-top:calc(18px + env(safe-area-inset-top));}
    .sb-footer{padding-bottom:calc(18px + env(safe-area-inset-bottom));}
    .sb-nav{flex:1 0 auto;}
  }
  /* Grand téléphone tenu en paysage (plus de 900px de large, à peine 400 de haut) : menu latéral resserré */
  @media(min-width:901px) and (max-height:560px){
    .sb-resto,.sb-admin{display:none;}
    .sb-logo{padding:10px 14px;margin-bottom:4px;}
    .sb-item{padding:7px 11px;}
    .sb-footer{padding-top:6px;}
  }
  /* Téléphone en paysage : le contenu ne passe pas sous l'encoche (viewport-fit=cover) */
  body{padding-left:env(safe-area-inset-left);padding-right:env(safe-area-inset-right);}
  @media(max-width:900px){
    .sidebar,.sidebar.collapsed{padding-left:max(4px,env(safe-area-inset-left));padding-right:max(4px,env(safe-area-inset-right));}
  }
  /* Téléphone et tablette portrait : la barre du haut passe sur plusieurs lignes, elle défile avec la page. */
  @media(max-width:900px){
    .topbar{position:static;}
  }
  /* Barre du haut : un libellé ne se coupe jamais en deux dans sa pastille ; s'il manque de place, c'est le groupe
     de boutons qui passe à la ligne (tablette paysage : 1024px moins le menu latéral). */
  .topbar{flex-wrap:wrap;row-gap:10px;column-gap:14px;}
  .topbar>div:last-child{flex-wrap:wrap;row-gap:8px;}
  .topbar .page-title,.topbar-state,.alert-pill,.staff-btn{white-space:nowrap;}
  @media(min-width:901px){
    .topbar>div:last-child{justify-content:flex-end;margin-left:auto;}
  }
  @media(min-width:901px) and (max-width:1180px){
    .ap-long,.ws-ind-label{display:none;}
  }
  /* En-tête de carte : quand le titre et son texte ou ses boutons ne tiennent pas côte à côte, ils passent l'un
     sous l'autre au lieu d'écraser le titre sur trois lignes. */
  .card-hd{flex-wrap:wrap;gap:8px 12px;}
  .card-hd>*{min-width:0;}
  /* Quatre indicateurs : 4 de front sur grand écran, 2 × 2 sinon — jamais 3 + 1 orphelin. */
  @media(min-width:421px){
    .kpi-row:has(>:nth-child(4):last-child){grid-template-columns:repeat(2,minmax(0,1fr));}
  }
  @media(min-width:1100px){
    .kpi-row:has(>:nth-child(4):last-child){grid-template-columns:repeat(4,minmax(0,1fr));}
  }
`;
