// Minimal type declarations for the parts of three.js this app touches (the 3D view's name
// labels, plus types 3d-force-graph's declarations refer to). Avoids adding @types/three.
declare module "three" {
  export class Vector2 {
    constructor(x?: number, y?: number);
  }
  export type WebGLRendererParameters = Record<string, unknown>;
  export type Renderer = unknown;
  export type Light = unknown;
  export type Scene = unknown;
  export type Camera = unknown;
  export type WebGLRenderer = unknown;
  export type Object3D = { position: { set(x: number, y: number, z: number): void }; visible: boolean };
  export type Material = unknown;
  export type BufferGeometry = unknown;
  export type Mesh = unknown;
  export type Line = unknown;
  export type Color = unknown;
  export type Vector3 = { x: number; y: number; z: number };
  export type Box3 = unknown;
  export type Group = unknown;
}

declare module "three/examples/jsm/renderers/CSS2DRenderer.js" {
  export class CSS2DRenderer {
    domElement: HTMLElement;
    constructor();
  }
  export class CSS2DObject {
    constructor(element: HTMLElement);
    position: { set(x: number, y: number, z: number): void };
    visible: boolean;
  }
}

declare module "three/examples/jsm/postprocessing/EffectComposer.js" {
  export class EffectComposer {
    addPass(pass: unknown): void;
  }
}

