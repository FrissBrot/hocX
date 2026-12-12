import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ClassificationBadge, LEVEL_KEYS, classificationKey } from "@/components/ui/classification-badge";
import { CLASSIFICATION_LEVELS } from "@/lib/permissions.generated";

describe("ClassificationBadge", () => {
  it("zeigt die Stufe als Text mit Bezeichnung, nicht nur als Farbe", () => {
    render(<ClassificationBadge level={2} />);
    expect(screen.getByText("Vertraulich")).toBeInTheDocument();
    expect(screen.getByLabelText("Klassifizierung: Vertraulich")).toBeInTheDocument();
  });

  it("kennt alle Stufen inklusive der reservierten Stufe des Vaults", () => {
    expect(classificationKey(0)).toBe("public");
    expect(classificationKey(1)).toBe("internal");
    expect(classificationKey(2)).toBe("confidential");
    expect(classificationKey(3)).toBe("strictly_confidential");
  });

  it("hat dieselben Stufen wie der Katalog", () => {
    expect([...LEVEL_KEYS]).toEqual([...CLASSIFICATION_LEVELS]);
  });

  it("zeigt nichts für unbekannte Stufen", () => {
    const { container } = render(<ClassificationBadge level={7} />);
    expect(container).toBeEmptyDOMElement();
    expect(classificationKey(-1)).toBeNull();
    expect(classificationKey(1.5)).toBeNull();
  });
});
