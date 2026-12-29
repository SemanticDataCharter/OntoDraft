/// <reference types="vite/client" />

// The package ships no types.
declare module "cytoscape-dagre" {
  import type { Ext } from "cytoscape";
  const register: Ext;
  export default register;
}
