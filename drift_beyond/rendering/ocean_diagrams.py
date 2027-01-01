"""Original qualitative diagrams for the January documentary sequence."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


DIAGRAMS = (
    ("Light weakens with depth", "Incoming sunlight", "Less light below", "Absorption and scattering depend on the water and wavelength."),
    ("A particle has several paths", "Material sinks", "Food, fragments, or sediment", "Consumption and breakdown can change how much reaches depth."),
    ("Reading a scattering layer", "Echo band at depth", "Echo band rises at night", "An acoustic band tracks a layer. Identification needs separate evidence."),
    ("Two viewing directions", "Look up toward silhouettes", "Look forward toward prey", "The barreleye can turn its tubular eyes between viewing directions."),
    ("Light can reduce contrast", "Dark silhouette against sky", "Ventral light fills the shadow", "Compare brightness from below at the same viewing angle."),
    ("One body, two fields of view", "Large eye faces upward", "Smaller eye watches below", "Compare the light backgrounds available to the two eyes."),
    ("The downward return", "Dim layer before sunrise", "Layer descends after dawn", "Species and water conditions can change the timing."),
    ("The feeding filter", "Water carries fine particles", "The mucus filter traps some", "An observed filter structure helps explain how suspended food is collected."),
    ("What the camera can show", "An animal enters the beam", "A strike is visible or absent", "An encounter alone does not establish a hunt."),
    ("Sound can bend through water", "Sound speed changes with depth", "Some paths return to depth", "Temperature and pressure shape the sound channel."),
    ("Motion of a drifting jelly", "Bell contracts", "Bell refills and relaxes", "Use nearby particles as a reference for drift when the frame allows."),
    ("Two scales of observation", "Sonar samples a wider layer", "Camera identifies visible animals", "A wider signal and a narrower image answer different questions."),
    ("From a survey to a close-up", "Bathymetry covers a broad area", "ROV resolves small features", "A flat contour can contain ripples, tracks, and scattered organisms."),
    ("Reading a mark in mud", "Measure shape and scale", "Compare possible origins", "A trail constrains explanations without necessarily identifying a species."),
    ("From moving mud to a deposit", "Dense current travels downslope", "Some sediment remains", "Instrument records and deposits capture different parts of one event."),
    ("Reading a trench cross-section", "Upper slope and wall", "Deeper trench floor", "Compare observations by depth, location, and survey method."),
    ("What a baited camera samples", "Bait draws some animals", "Camera records arrivals", "The visible animals are a sample shaped by bait and field of view."),
    ("A path through fractured rock", "Water enters fractures", "Minerals record interaction", "A mineral vein preserves evidence of circulation, not the exact path."),
    ("At the vent mixing boundary", "Hot fluid exits the chimney", "Fluid mixes with seawater", "Chemistry and temperature change across the mixing zone."),
    ("Three clues to a seep", "Bubbles or pale microbial mats", "Chemical analysis of a sample", "Match visual clues with chemistry before identifying a seep."),
    ("From depth to time", "Read the layers in order", "Tie depths to dated horizons", "A depth scale becomes an age scale only with independent evidence."),
    ("Water and particles go different ways", "Water rises toward the surface", "Some particles stay below", "Keep the upwelling path separate from the path of settled particles."),
)


def draw_ocean_diagram(index: int, destination: Path, font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
                       caption_font: ImageFont.ImageFont | ImageFont.FreeTypeFont) -> None:
    title, before, after, caption = DIAGRAMS[index - 1]
    image = Image.new("RGB", (1280, 720), (9, 29, 42))
    draw = ImageDraw.Draw(image)
    draw.text((100, 120), title, font=font, fill=(216, 243, 249))
    for x, text in ((96, before), (692, after)):
        draw.rounded_rectangle((x, 262, x + 492, 452), radius=20, fill=(17, 54, 70), outline=(84, 172, 180), width=3)
        draw.text((x + 246, 358), text, font=caption_font, fill=(232, 249, 249), anchor="mm")
    draw.line((610, 357, 662, 357), fill=(114, 221, 223), width=5)
    draw.polygon([(674, 357), (654, 343), (654, 371)], fill=(114, 221, 223))
    draw.text((640, 553), caption, font=caption_font, fill=(174, 211, 226), anchor="mm")
    draw.text((640, 615), "QUALITATIVE DIAGRAM · DRIFT BEYOND", font=caption_font, fill=(126, 185, 203), anchor="mm")
    image.save(destination)
