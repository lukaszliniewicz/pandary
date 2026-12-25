import { describe, expect, it } from "vitest";

import { buildModelDefaults } from "./providerPayloads";

describe("buildModelDefaults embedding profiles", () => {
  it("describes the SigLIP 2 base local server preset", () => {
    const defaults = buildModelDefaults({
      apiDialect: "openai_embeddings",
      embeddingProfile: "siglip2_base",
      nativeDimensions: 768,
      embeddingLicense:
        "Apache-2.0 (onnx-community/siglip2-base-patch16-224-ONNX)",
      embeddingQueryTemplate: "",
      embeddingDocumentTemplate: "",
      embeddingInputStyle: "data_url",
      requestedDimensions: undefined,
      embeddingQueryTaskType: "",
      embeddingDocumentTaskType: "",
      embeddingAutoTruncate: true,
      vertexEmbeddingLocation: "global",
      embeddingDocumentOcr: false,
      embeddingAudioTrackExtraction: false,
      generationDefaultsJson: "{}",
      imageQuality: "native",
      structuredOutputMode: "json_object",
      imagePolicy: null,
    });

    expect(defaults).toEqual({
      embedding_profile: "siglip2_base",
      native_dimensions: 768,
      license: "Apache-2.0 (onnx-community/siglip2-base-patch16-224-ONNX)",
      embedding_input_style: "data_url",
    });
  });

  it("keeps requested dimensions for the SigLIP 2 profile", () => {
    const defaults = buildModelDefaults({
      apiDialect: "openai_embeddings",
      embeddingProfile: "siglip2_base",
      nativeDimensions: 768,
      embeddingLicense: "Apache-2.0",
      embeddingQueryTemplate: "",
      embeddingDocumentTemplate: "",
      embeddingInputStyle: "data_url",
      requestedDimensions: 512,
      embeddingQueryTaskType: "",
      embeddingDocumentTaskType: "",
      embeddingAutoTruncate: true,
      vertexEmbeddingLocation: "global",
      embeddingDocumentOcr: false,
      embeddingAudioTrackExtraction: false,
      generationDefaultsJson: "{}",
      imageQuality: "native",
      structuredOutputMode: "json_object",
      imagePolicy: null,
    });

    expect(defaults.dimensions).toBe(512);
  });

  it("leaves embedding metadata out for custom profiles", () => {
    const defaults = buildModelDefaults({
      apiDialect: "openai_embeddings",
      embeddingProfile: "custom",
      nativeDimensions: undefined,
      embeddingLicense: "",
      embeddingQueryTemplate: "",
      embeddingDocumentTemplate: "",
      embeddingInputStyle: "plain",
      requestedDimensions: undefined,
      embeddingQueryTaskType: "",
      embeddingDocumentTaskType: "",
      embeddingAutoTruncate: true,
      vertexEmbeddingLocation: "global",
      embeddingDocumentOcr: false,
      embeddingAudioTrackExtraction: false,
      generationDefaultsJson: "{}",
      imageQuality: "native",
      structuredOutputMode: "json_object",
      imagePolicy: null,
    });

    expect(defaults).toEqual({ embedding_input_style: "plain" });
  });
});
