from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


EMU_PER_INCH = 914400
SLIDE_WIDTH = 13.333
SLIDE_HEIGHT = 7.5

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"


@dataclass
class SlideSpec:
    title: str
    lines: list[str]
    subtitle: str | None = None
    body_font_size: int = 20


SLIDES = [
    SlideSpec(
        title="Orchestrator",
        subtitle="Architecture overview, design decisions, and runtime behavior",
        lines=[
            "For team review",
            "Scope: registry, orchestrator, service, interrupt flow, and response assembly",
            "Based on the current implementation in this repo",
        ],
        body_font_size=22,
    ),
    SlideSpec(
        title="What We Needed",
        lines=[
            "- Call multiple agents/tools in one request",
            "- Keep tool code reusable and not tightly coupled to orchestrator or UI",
            "- Support sync and async execution consistently",
            "- Support workflow pauses with interrupt/resume",
            "- Return deterministic structured UI results instead of relying on raw LLM wording",
            "- Prevent stale tool records from leaking into later turns",
        ],
    ),
    SlideSpec(
        title="Why We Chose This Approach",
        lines=[
            "- Strict ToolRegistry gives one predictable registration path for every tool",
            "- NormalizedToolAdapter creates one runtime contract: ToolOutcome",
            "- Tools return domain models or raise ToolFailure; orchestration mapping stays outside tool code",
            "- share_agent hides approval and dispatch complexity behind a standard tool interface",
            "- OrchestrationService owns UI response building and turn-level cleanup",
        ],
    ),
    SlideSpec(
        title="System Overview",
        lines=[
            "POST /chat",
            "  -> OrchestrationService.handle_async(...)",
            "  -> compiled create_agent orchestrator",
            "  -> registry.get_tools()",
            "  -> NormalizedToolAdapter",
            "  -> summary_agent / share_agent",
            "  -> ToolCallLoggingMiddleware writes ExecutionRecord to execution_log",
            "  -> ResponseAssembler builds UserResponse",
        ],
        body_font_size=18,
    ),
    SlideSpec(
        title="Core Building Blocks",
        lines=[
            "- ToolRegistry: validates tools, infers metadata, stores minimal contracts",
            "- NormalizedToolAdapter: sync/async invoke, normalization, ToolFailure handling",
            "- ToolCallLoggingMiddleware: logs tool lifecycle and records ExecutionRecord",
            "- ResponseAssembler: converts execution records into UI-facing tool results",
            "- MemorySaver: per-conversation messages and interrupt checkpoints",
        ],
    ),
    SlideSpec(
        title="Happy Path: Summary Then Share",
        lines=[
            "- Orchestrator calls summary_agent with focused content_to_summarize",
            "- summary_agent returns SummaryToolOutput",
            "- Orchestrator passes summary into share_agent.message_to_share",
            "- share_agent dispatches through its internal dispatcher to send_email or send_slack",
            "- Final response.answer becomes an array when multiple tools completed",
            "- result.tool_results preserves the structured outputs for UI consumption",
        ],
    ),
    SlideSpec(
        title="Interrupt Path",
        lines=[
            "- summary_agent completes first and is recorded in execution_log",
            "- share_agent prepares recipient/message and calls interrupt(...)",
            "- service sees both __interrupt__ and prior execution records",
            "- First response now includes summary output plus the interrupt question together",
            "- Next user turn resumes the same conversation thread with Command(resume=...)",
        ],
    ),
    SlideSpec(
        title="State Decisions",
        lines=[
            "- Messages and pending interrupts stay in MemorySaver per conversation_id",
            "- execution_log accumulates only within a single run so multi-tool output is preserved",
            "- service clears execution_log after every response using Overwrite([])",
            "- Reason: execution_log is UI bookkeeping, not long-lived model context",
            "- This keeps later turns clean while still allowing partial results before an interrupt",
        ],
    ),
    SlideSpec(
        title="Benefits and Tradeoffs",
        lines=[
            "Benefits:",
            "- Reusable tool implementations",
            "- Deterministic UI responses from execution records",
            "- Consistent sync/async support",
            "- Easier to add new agents as tools",
            "Tradeoffs:",
            "- More adapter and service code",
            "- MemorySaver is not durable",
            "- Behavior changes need docs and tests to stay aligned",
        ],
    ),
    SlideSpec(
        title="Recommended Next Steps",
        lines=[
            "- Replace MemorySaver with a persistent checkpointer",
            "- Extract externally reusable tools into their own package/repo when ready",
            "- Install full dev dependencies in the local venv for pytest and presentation tooling",
            "- Consider richer presenters or UI cards once the response contract stabilizes",
            "- Keep Trace.md and ../Orchestrator_ARCHITECTURE.md updated alongside behavior changes",
        ],
    ),
]


def emu(inches: float) -> int:
    return int(inches * EMU_PER_INCH)


def paragraph_xml(text: str, *, size_pt: int, bold: bool = False) -> str:
    size = size_pt * 100
    bold_attr = ' b="1"' if bold else ""
    safe = escape(text)
    return (
        f'<a:p>'
        f'<a:r><a:rPr lang="en-US" sz="{size}"{bold_attr}/><a:t>{safe}</a:t></a:r>'
        f'<a:endParaRPr lang="en-US" sz="{size}"/>'
        f'</a:p>'
    )


def textbox_xml(
    *,
    shape_id: int,
    name: str,
    x: float,
    y: float,
    w: float,
    h: float,
    paragraphs: list[str],
    size_pt: int,
    bold_first: bool = False,
) -> str:
    paras = []
    for index, line in enumerate(paragraphs):
        paras.append(paragraph_xml(line, size_pt=size_pt, bold=bold_first and index == 0))
    if not paras:
        paras.append(paragraph_xml("", size_pt=size_pt))
    return f"""<p:sp>
<p:nvSpPr>
  <p:cNvPr id="{shape_id}" name="{escape(name)}"/>
  <p:cNvSpPr txBox="1"/>
  <p:nvPr/>
</p:nvSpPr>
<p:spPr>
  <a:xfrm>
    <a:off x="{emu(x)}" y="{emu(y)}"/>
    <a:ext cx="{emu(w)}" cy="{emu(h)}"/>
  </a:xfrm>
  <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
  <a:noFill/>
  <a:ln><a:noFill/></a:ln>
</p:spPr>
<p:txBody>
  <a:bodyPr wrap="square" anchor="t"/>
  <a:lstStyle/>
  {''.join(paras)}
</p:txBody>
</p:sp>"""


def slide_xml(spec: SlideSpec) -> str:
    shapes = [
        textbox_xml(
            shape_id=2,
            name="Title",
            x=0.7,
            y=0.45,
            w=12.0,
            h=0.75,
            paragraphs=[spec.title],
            size_pt=28,
            bold_first=True,
        ),
    ]
    next_y = 1.2
    next_id = 3
    if spec.subtitle:
        shapes.append(
            textbox_xml(
                shape_id=next_id,
                name="Subtitle",
                x=0.7,
                y=1.2,
                w=12.0,
                h=0.55,
                paragraphs=[spec.subtitle],
                size_pt=16,
            )
        )
        next_y = 1.85
        next_id += 1
    shapes.append(
        textbox_xml(
            shape_id=next_id,
            name="Body",
            x=0.9,
            y=next_y,
            w=11.7,
            h=5.2,
            paragraphs=spec.lines,
            size_pt=spec.body_font_size,
        )
    )
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
  <p:cSld>
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr>
        <a:xfrm>
          <a:off x="0" y="0"/>
          <a:ext cx="0" cy="0"/>
          <a:chOff x="0" y="0"/>
          <a:chExt cx="0" cy="0"/>
        </a:xfrm>
      </p:grpSpPr>
      {''.join(shapes)}
    </p:spTree>
  </p:cSld>
  <p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sld>
"""


def slide_rels_xml() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
</Relationships>
"""


def content_types_xml(slide_count: int) -> str:
    overrides = [
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
    ]
    for idx in range(1, slide_count + 1):
        overrides.append(
            f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  {''.join(overrides)}
</Types>
"""


def root_rels_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>
"""


def presentation_xml(slide_count: int) -> str:
    slide_ids = []
    for idx in range(1, slide_count + 1):
        slide_ids.append(f'<p:sldId id="{255 + idx}" r:id="rId{idx + 1}"/>')
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
  <p:sldMasterIdLst>
    <p:sldMasterId id="2147483648" r:id="rId1"/>
  </p:sldMasterIdLst>
  <p:sldIdLst>
    {''.join(slide_ids)}
  </p:sldIdLst>
  <p:sldSz cx="{emu(SLIDE_WIDTH)}" cy="{emu(SLIDE_HEIGHT)}"/>
  <p:notesSz cx="6858000" cy="9144000"/>
  <p:defaultTextStyle>
    <a:defPPr/>
    <a:lvl1pPr marL="0" indent="0"/>
    <a:lvl2pPr marL="457200" indent="0"/>
    <a:lvl3pPr marL="914400" indent="0"/>
  </p:defaultTextStyle>
</p:presentation>
"""


def presentation_rels_xml(slide_count: int) -> str:
    rels = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
    ]
    for idx in range(1, slide_count + 1):
        rels.append(
            f'<Relationship Id="rId{idx + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>'
        )
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  {''.join(rels)}
</Relationships>
"""


def slide_master_xml() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">
  <p:cSld name="Architecture Master">
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr>
        <a:xfrm>
          <a:off x="0" y="0"/>
          <a:ext cx="0" cy="0"/>
          <a:chOff x="0" y="0"/>
          <a:chExt cx="0" cy="0"/>
        </a:xfrm>
      </p:grpSpPr>
    </p:spTree>
  </p:cSld>
  <p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
  <p:sldLayoutIdLst>
    <p:sldLayoutId id="2147483649" r:id="rId1"/>
  </p:sldLayoutIdLst>
  <p:txStyles>
    <p:titleStyle><a:lvl1pPr algn="l"/></p:titleStyle>
    <p:bodyStyle><a:lvl1pPr marL="0" indent="0"/></p:bodyStyle>
    <p:otherStyle><a:defPPr/></p:otherStyle>
  </p:txStyles>
</p:sldMaster>
"""


def slide_master_rels_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>
</Relationships>
"""


def slide_layout_xml() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" type="blank" preserve="1">
  <p:cSld name="Blank">
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr>
        <a:xfrm>
          <a:off x="0" y="0"/>
          <a:ext cx="0" cy="0"/>
          <a:chOff x="0" y="0"/>
          <a:chExt cx="0" cy="0"/>
        </a:xfrm>
      </p:grpSpPr>
    </p:spTree>
  </p:cSld>
  <p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>
"""


def slide_layout_rels_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>
</Relationships>
"""


def theme_xml() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="{NS_A}" name="Summary Share Theme">
  <a:themeElements>
    <a:clrScheme name="SummaryShare">
      <a:dk1><a:srgbClr val="1F2937"/></a:dk1>
      <a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>
      <a:dk2><a:srgbClr val="111827"/></a:dk2>
      <a:lt2><a:srgbClr val="F3F4F6"/></a:lt2>
      <a:accent1><a:srgbClr val="2563EB"/></a:accent1>
      <a:accent2><a:srgbClr val="0F766E"/></a:accent2>
      <a:accent3><a:srgbClr val="B45309"/></a:accent3>
      <a:accent4><a:srgbClr val="7C3AED"/></a:accent4>
      <a:accent5><a:srgbClr val="BE123C"/></a:accent5>
      <a:accent6><a:srgbClr val="374151"/></a:accent6>
      <a:hlink><a:srgbClr val="2563EB"/></a:hlink>
      <a:folHlink><a:srgbClr val="7C3AED"/></a:folHlink>
    </a:clrScheme>
    <a:fontScheme name="SummaryShare">
      <a:majorFont>
        <a:latin typeface="Aptos Display"/>
        <a:ea typeface=""/>
        <a:cs typeface=""/>
      </a:majorFont>
      <a:minorFont>
        <a:latin typeface="Aptos"/>
        <a:ea typeface=""/>
        <a:cs typeface=""/>
      </a:minorFont>
    </a:fontScheme>
    <a:fmtScheme name="SummaryShare">
      <a:fillStyleLst>
        <a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
        <a:solidFill><a:schemeClr val="accent1"/></a:solidFill>
        <a:solidFill><a:schemeClr val="accent2"/></a:solidFill>
      </a:fillStyleLst>
      <a:lnStyleLst>
        <a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>
        <a:ln w="25400"><a:solidFill><a:schemeClr val="accent1"/></a:solidFill></a:ln>
        <a:ln w="38100"><a:solidFill><a:schemeClr val="accent2"/></a:solidFill></a:ln>
      </a:lnStyleLst>
      <a:effectStyleLst>
        <a:effectStyle/>
        <a:effectStyle/>
        <a:effectStyle/>
      </a:effectStyleLst>
      <a:bgFillStyleLst>
        <a:solidFill><a:schemeClr val="lt1"/></a:solidFill>
        <a:solidFill><a:schemeClr val="lt2"/></a:solidFill>
        <a:solidFill><a:schemeClr val="dk1"/></a:solidFill>
      </a:bgFillStyleLst>
    </a:fmtScheme>
  </a:themeElements>
  <a:objectDefaults/>
  <a:extraClrSchemeLst/>
</a:theme>
"""


def core_xml() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>Orchestrator Architecture</dc:title>
  <dc:subject>Architecture presentation</dc:subject>
  <dc:creator>Codex</dc:creator>
  <cp:keywords>architecture, orchestrator, tools, interrupt</cp:keywords>
  <dc:description>Architecture deck for Orchestrator</dc:description>
  <cp:lastModifiedBy>Codex</cp:lastModifiedBy>
  <dcterms:created xsi:type="dcterms:W3CDTF">{timestamp}</dcterms:created>
  <dcterms:modified xsi:type="dcterms:W3CDTF">{timestamp}</dcterms:modified>
</cp:coreProperties>
"""


def app_xml(slide_count: int) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">
  <Application>Microsoft Office PowerPoint</Application>
  <PresentationFormat>Widescreen</PresentationFormat>
  <Slides>{slide_count}</Slides>
  <Notes>0</Notes>
  <HiddenSlides>0</HiddenSlides>
  <MMClips>0</MMClips>
  <ScaleCrop>false</ScaleCrop>
  <HeadingPairs>
    <vt:vector size="2" baseType="variant">
      <vt:variant><vt:lpstr>Theme</vt:lpstr></vt:variant>
      <vt:variant><vt:i4>1</vt:i4></vt:variant>
    </vt:vector>
  </HeadingPairs>
  <TitlesOfParts>
    <vt:vector size="1" baseType="lpstr">
      <vt:lpstr>Architecture Deck</vt:lpstr>
    </vt:vector>
  </TitlesOfParts>
  <Company>OpenAI</Company>
  <LinksUpToDate>false</LinksUpToDate>
  <SharedDoc>false</SharedDoc>
  <HyperlinksChanged>false</HyperlinksChanged>
  <AppVersion>16.0000</AppVersion>
</Properties>
"""


def build_pptx(output_path: Path) -> None:
    slide_count = len(SLIDES)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output_path, "w", compression=ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml(slide_count))
        zf.writestr("_rels/.rels", root_rels_xml())
        zf.writestr("docProps/core.xml", core_xml())
        zf.writestr("docProps/app.xml", app_xml(slide_count))
        zf.writestr("ppt/presentation.xml", presentation_xml(slide_count))
        zf.writestr("ppt/_rels/presentation.xml.rels", presentation_rels_xml(slide_count))
        zf.writestr("ppt/slideMasters/slideMaster1.xml", slide_master_xml())
        zf.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            slide_master_rels_xml(),
        )
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", slide_layout_xml())
        zf.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            slide_layout_rels_xml(),
        )
        zf.writestr("ppt/theme/theme1.xml", theme_xml())
        for idx, slide in enumerate(SLIDES, start=1):
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml(slide))
            zf.writestr(f"ppt/slides/_rels/slide{idx}.xml.rels", slide_rels_xml())


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    output_path = project_root.parent / "Orchestrator_Architecture_Deck.pptx"
    build_pptx(output_path)
    print(output_path)


if __name__ == "__main__":
    main()
