"""Small OFD packages exercise page geometry, templates, resources and safe failure."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pypdfium2 as pdfium
from pypdf import PdfReader
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase

import ofd


def fixture():
    img = BytesIO()
    Image.new("RGB", (16, 16), "#0077ff").save(img, format="PNG")
    return {
        "OFD.xml": """<ofd:OFD xmlns:ofd="http://www.ofdspec.org/2016"><ofd:DocBody>
            <ofd:DocRoot>Doc/Doc.xml</ofd:DocRoot></ofd:DocBody></ofd:OFD>""",
        "Doc/Doc.xml": """<Document><CommonData>
            <PageArea><PhysicalBox>0 0 120 80</PhysicalBox></PageArea>
            <PublicRes>Resources.xml</PublicRes>
            <TemplatePage ID="Template1" BaseLoc="/Doc/Template.xml"/>
            </CommonData><Pages><Page ID="1" BaseLoc="Pages/A.xml"/>
            <Page ID="2" BaseLoc="Pages/B.xml"/></Pages></Document>""",
        "Doc/Resources.xml": """<Res BaseLoc="Res">
            <DrawParams><DrawParam ID="3" Fill="true" Stroke="false"><FillColor Value="#ff 0 0"/></DrawParam>
            <DrawParam ID="4" Relative="3"/></DrawParams>
            <Fonts><Font ID="2" FontName="微软雅黑"/></Fonts>
            <MultiMedias><MultiMedia ID="1" Type="Image"><MediaFile>Embedded.png</MediaFile></MultiMedia></MultiMedias>
            </Res>""",
        "Doc/Res/Embedded.png": img.getvalue(),
        "Doc/Template.xml": """<Page><Content><Layer DrawParam="4"><PathObject Boundary="10 10 20 20">
            <AbbreviatedData>M0 0L20 0L20 20L0 20C</AbbreviatedData>
            </PathObject></Layer></Content></Page>""",
        "Doc/Pages/A.xml": """<Page><Template TemplateID="Template1"/>
            <Content><Layer><PageBlock>
            <ImageObject Boundary="50 10 20 20" ResourceID="1" CTM="20 0 0 20 0 0"/>
            <TextObject Boundary="10 50 100 15" Font="2" Size="5">
            <TextCode X="1" Y="5" DeltaX="g 4 3.5">HELLO</TextCode>
            <TextCode X="45" Y="5" DeltaX="5">你好</TextCode>
            </TextObject></PageBlock></Layer></Content></Page>""",
        "Doc/Pages/B.xml": """<Page><Area><PhysicalBox>0 0 70 100</PhysicalBox></Area>
            <Content><Layer><PathObject Boundary="10 10 40 40" Stroke="true" LineWidth="1">
            <AbbreviatedData>M0 0Q10 10 20 0B25 3 30 5 35 0</AbbreviatedData>
            </PathObject></Layer></Content></Page>""",
    }


def comparison_fixture():
    """One self-contained page, with the same file used for desktop comparisons."""
    return {
        "OFD.xml": """<OFD xmlns="http://www.ofdspec.org/2016" Version="1.0" DocType="OFD">
        <DocBody><DocInfo><DocID>9AB24DF034F144938A08BB100E1C2A1C</DocID><Title>版式测试</Title></DocInfo>
        <DocRoot>Doc_0/Document.xml</DocRoot></DocBody></OFD>""",
        "Doc_0/Document.xml": """<Document xmlns="http://www.ofdspec.org/2016">
        <CommonData><MaxUnitID>27</MaxUnitID><PageArea><PhysicalBox>0 0 150 90</PhysicalBox></PageArea>
        <PublicRes>PublicRes.xml</PublicRes></CommonData><Pages><Page ID="1" BaseLoc="Page.xml"/></Pages>
        <Annotations>Annotations.xml</Annotations></Document>""",
        "Doc_0/PublicRes.xml": """<Res xmlns="http://www.ofdspec.org/2016" BaseLoc="Res">
        <ColorSpaces><ColorSpace ID="2" Type="RGB" BitsPerComponent="4"/></ColorSpaces>
        <Fonts><Font ID="3" FontName="Arial"/></Fonts>
        <MultiMedias><MultiMedia ID="4" Type="Image" Format="PNG"><MediaFile>Blue.png</MediaFile>
        </MultiMedia></MultiMedias></Res>""",
        "Doc_0/Res/Blue.png": fixture()["Doc/Res/Embedded.png"],
        "Doc_0/Page.xml": """<Page xmlns="http://www.ofdspec.org/2016"><Content><Layer ID="5">
        <TextObject ID="6" Boundary="10 5 130 15" Font="3" Size="6">
        <FillColor Value="12 42 87"/><TextCode X="0" Y="9">OFD   /   01     VECTOR    IMAGE    COLOR</TextCode></TextObject>
        <PathObject ID="7" Boundary="10 25 35 30" Stroke="false" Fill="true">
        <FillColor><Pattern Width="5" Height="5"><CellContent>
        <PathObject ID="8" Boundary="0 0 5 5" Stroke="false" Fill="true">
        <FillColor Value="0 145 125"/><AbbreviatedData>M 0 0 L 4 0 L 4 4 L 0 4 C</AbbreviatedData>
        </PathObject></CellContent></Pattern></FillColor>
        <AbbreviatedData>M 0 0 L 35 0 L 35 30 L 0 30 C</AbbreviatedData></PathObject>
        <ImageObject ID="9" Boundary="57 25 35 30" ResourceID="4" CTM="45 0 0 44 -5 -7"/>
        <PathObject ID="10" Boundary="104 25 35 30" Stroke="false" Fill="true">
        <FillColor ColorSpace="2" Value="15 7 1"/><AbbreviatedData>M 0 0 L 35 0 L 35 30 L 0 30 C</AbbreviatedData>
        </PathObject></Layer></Content></Page>""",
        "Doc_0/Annotations.xml": """<Annotations xmlns="http://www.ofdspec.org/2016">
        <Page PageID="1"><FileLoc>Annot.xml</FileLoc></Page></Annotations>""",
        "Doc_0/Annot.xml": """<PageAnnot xmlns="http://www.ofdspec.org/2016">
        <Annot ID="26" Type="Path" Creator="QA" LastModDate="2025-01-01">
        <Appearance Boundary="10 68 129 6"><PathObject ID="27" Boundary="0 0 129 6" LineWidth="2">
        <StrokeColor Value="118 72 179"/><AbbreviatedData>M 0 3 L 129 3</AbbreviatedData></PathObject>
        </Appearance></Annot></PageAnnot>""",
    }


def clip_fixture():
    """Four independent image clips and two text runs on one self-contained page."""
    data = comparison_fixture()
    data["Doc_0/PublicRes.xml"] = data["Doc_0/PublicRes.xml"].replace("</Res>",
        '<DrawParams><DrawParam ID="14" LineWidth="6" Cap="Round"/></DrawParams></Res>')
    data["Doc_0/Page.xml"] = """<Page><Content><Layer ID="5">
      <ImageObject ID="6" Boundary="10 10 50 30" ResourceID="4">
        <Clips><Clip>
          <Area><Path Boundary="0 0 35 30"><AbbreviatedData>M0 0L35 0L35 30L0 30C</AbbreviatedData></Path></Area>
          <Area><Path Boundary="15 0 35 30"><AbbreviatedData>M0 0L0 30L35 30L35 0C</AbbreviatedData></Path></Area>
        </Clip></Clips>
      </ImageObject>
      <ImageObject ID="7" Boundary="10 40 50 25" ResourceID="4">
        <Clips><Clip><Area DrawParam="14" CTM="1 0 0 1 0 5">
          <Path Boundary="0 0 50 20" Fill="false" Stroke="true"><AbbreviatedData>M8 10L42 10</AbbreviatedData></Path>
        </Area></Clip></Clips>
      </ImageObject>
      <ImageObject ID="8" Boundary="70 10 30 30" ResourceID="4">
        <Clips><Clip><Area>
          <Path Boundary="2 2 12 26" CTM="0 1 -1 0 26 0"><AbbreviatedData>M0 0L26 0L26 26L0 26C</AbbreviatedData></Path>
        </Area></Clip></Clips>
      </ImageObject>
      <ImageObject ID="9" Boundary="70 40 30 25" ResourceID="4">
        <Clips><Clip><Area>
          <Path Boundary="0 0 10 10"><AbbreviatedData>M15 0L20 0L20 20L15 20C</AbbreviatedData></Path>
        </Area></Clip></Clips>
      </ImageObject>
      <TextObject ID="10" Boundary="110 10 20 30" Font="3" HScale="0.48" ReadDirection="90" Size="10">
        <TextCode X="0" Y="9">ABC</TextCode>
      </TextObject>
      <TextObject ID="11" Boundary="105 49 30 25" Font="3" ReadDirection="90" CharDirection="90" Size="8">
        <TextCode X="5" Y="2" DeltaY="16">AA</TextCode>
      </TextObject>
    </Layer></Content></Page>"""
    return data


class ConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.src = Path(self.temp.name) / "测试.ofd"
        self.dest = self.src.with_suffix(".pdf")

    def tearDown(self):
        self.temp.cleanup()

    def write(self, data):
        with ZipFile(self.src, "x", compression=ZIP_DEFLATED) as z:
            for name, body in data.items():
                z.writestr(name, body)

    def convert(self):
        ofd.convert(str(self.src), str(self.dest))

    def test_pages_template_image_text(self):
        self.write(fixture())
        before = self.src.read_bytes()
        self.convert()
        self.assertEqual(before, self.src.read_bytes())
        reader = PdfReader(self.dest)
        self.assertEqual(len(reader.pages), 2)
        for page, (w, h) in zip(reader.pages, [(120, 80), (70, 100)]):
            self.assertAlmostEqual(float(page.mediabox.width), w * 72 / 25.4, delta=1)
            self.assertAlmostEqual(float(page.mediabox.height), h * 72 / 25.4, delta=1)
        doc = pdfium.PdfDocument(str(self.dest))
        try:
            page = doc[0]
            bitmap = page.render(scale=254/72)
            im = bitmap.to_pil().convert("RGB")
            self.assertGreater(im.getpixel((180, 180))[0], 235)
            self.assertLess(im.getpixel((180, 180))[1], 20)
            self.assertGreater(im.getpixel((570, 180))[2], 230)
            self.assertLess(im.getpixel((570, 180))[0], 30)
            self.assertEqual(im.getpixel((400, 180)), (255, 255, 255))
            if "Microsoft YaHei" in QFontDatabase.families():
                self.assertLess(im.crop((100, 500, 360, 570)).convert("L").getextrema()[0], 30)
                self.assertLess(im.crop((535, 500, 665, 570)).convert("L").getextrema()[0], 30)
                self.assertIn("HELLO", "".join(reader.pages[0].extract_text().split()))
                self.assertIn("你好", reader.pages[0].extract_text())
        finally:
            doc.close()
        original = self.dest.read_bytes()
        with self.assertRaises(FileExistsError):
            self.convert()
        self.assertEqual(original, self.dest.read_bytes())

    def raster(self):
        doc = pdfium.PdfDocument(str(self.dest))
        try:
            return doc[0].render(scale=254/72).to_pil().convert("RGB")
        finally:
            doc.close()

    def test_desktop_comparison_fixture(self):
        self.write(comparison_fixture())
        self.convert()
        im = self.raster()
        self.assertEqual(im.size, (1500, 900))
        for row in range(6):
            for col in range(7):
                self.assertEqual(im.getpixel((120+50*col, 270+50*row)), (0, 145, 125))
                self.assertEqual(im.getpixel((145+50*col, 270+50*row)), (255, 255, 255))
        for xy in [(580, 220), (580, 565), (545, 310), (945, 310)]:
            self.assertEqual(im.getpixel(xy), (255, 255, 255))
        self.assertEqual(im.getpixel((580, 270)), (0, 119, 255))
        self.assertEqual(im.getpixel((1070, 270)), (255, 119, 17))
        self.assertEqual(im.getpixel((300, 710)), (118, 72, 179))
        self.assertLess(im.crop((100, 50, 1400, 200)).convert("L").getextrema()[0], 65)
        if "Arial" in QFontDatabase.families():
            self.assertIn("VECTOR", PdfReader(self.dest).pages[0].extract_text())

    def test_clip_union_opposite_winding_and_drawparam_stroke(self):
        self.write(clip_fixture())
        self.convert()
        im = self.raster()
        blue, white = (0, 119, 255), (255, 255, 255)
        for x in (160, 370, 560):
            self.assertEqual(im.getpixel((x, 250)), blue)
        # Area translation moves a horizontal stroked clip to y=550.
        for point in ((155, 550), (300, 535), (300, 565)):
            self.assertEqual(im.getpixel(point), blue)
        for point in ((125, 550), (300, 475), (300, 605), (640, 250)):
            self.assertEqual(im.getpixel(point), white)

    def test_clip_boundary_after_rotation_and_empty_area(self):
        self.write(clip_fixture())
        self.convert()
        im = self.raster()
        self.assertEqual(im.getpixel((785, 250)), (0, 119, 255))
        self.assertEqual(im.getpixel((910, 250)), (255, 255, 255))
        self.assertEqual(im.getpixel((880, 550)), (255, 255, 255))

    def test_vertical_advance_is_independent_of_horizontal_scale(self):
        self.write(clip_fixture())
        self.convert()
        im = self.raster().convert("L")
        for y in (140, 240, 340):
            self.assertLess(im.crop((1100, y, 1170, y + 59)).getextrema()[0], 90)
        # Explicit pitch still wins. A 90-degree glyph rotation keeps its narrow baseline.
        self.assertLess(im.crop((1090, 670, 1188, 720)).getextrema()[0], 90)
        self.assertEqual(im.crop((1090, 600, 1188, 660)).getextrema()[0], 255)

    def test_embedded_jpeg2000_replacement_and_rotation(self):
        from PIL import features
        if not features.check_codec("jpg_2000"):
            self.skipTest("Pillow was built without JPEG 2000")
        data = fixture()
        source = Image.new("RGB", (40, 40), "#0077ff")
        source.paste("#ff9900", (0, 0, 20, 40))
        encoded = BytesIO()
        source.save(encoded, format="JPEG2000")
        data["Doc/Res/Two.jp2"] = encoded.getvalue()
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace(
            "</MultiMedias>", '<MultiMedia ID="8" Type="Image" Format="JP2">'
            '<MediaFile>Two.jp2</MediaFile></MultiMedia></MultiMedias>')
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
          <ImageObject Boundary="20 20 40 40" CTM="0 40 -40 0 40 0" ResourceID="8" Substitution="1"/>
        </Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster()
        # The PDF writer can quantize a nonuniform image during re-encoding.
        for y, expected in [(310, (255, 153, 0)), (490, (0, 119, 255))]:
            for actual, channel in zip(im.getpixel((400, y)), expected):
                self.assertAlmostEqual(actual, channel, delta=2)
        self.assertEqual(im.getpixel((660, 400)), (255, 255, 255))

    def test_pattern_step_flip_transform_and_stroke(self):
        data = comparison_fixture()
        xml = data["Doc_0/Page.xml"].replace('Width="5" Height="5"',
            'Width="5" Height="5" CTM="1 0 0 1 1 0" ReflectMethod="RowAndColumn" XStep="7" YStep="6"')
        xml = xml.replace('Stroke="false" Fill="true">\n        <FillColor><Pattern',
                          'Stroke="true" Fill="false" LineWidth="10"><StrokeColor><Pattern')
        data["Doc_0/Page.xml"] = xml.replace('</Pattern></FillColor>', '</Pattern></StrokeColor>')
        self.write(data)
        self.convert()
        im = self.raster()
        for xy in [(120, 270), (195, 270), (120, 325)]:
            self.assertEqual(im.getpixel(xy), (0, 145, 125))
        for xy in [(105, 270), (160, 270), (185, 270), (120, 315), (255, 390)]:
            self.assertEqual(im.getpixel(xy), (255, 255, 255))

    def test_pattern_cell_budget_and_no_partial_output(self):
        data = comparison_fixture()
        data["Doc_0/Page.xml"] = data["Doc_0/Page.xml"].replace('Width="5" Height="5"',
                                                              'Width=".01" Height=".01"')
        self.write(data)
        with self.assertRaisesRegex(ValueError, "底纹单元过多"):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_textcode_inherits_line_origin_and_clips_overflow(self):
        data = fixture()
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <TextObject Boundary="10 10 20 50" Font="2" Size="10">
            <TextCode X="1" Y="10" DeltaX="12">AAA</TextCode>
            <TextCode Y="30">A</TextCode></TextObject></Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster().convert("L")
        self.assertLess(im.crop((105, 310, 195, 401)).getextrema()[0], 50)
        self.assertEqual(im.crop((305, 100, 560, 410)).getextrema()[0], 255)

    def test_palette_16_bit_default_and_dash_border(self):
        data = comparison_fixture()
        data["Doc_0/PublicRes.xml"] = data["Doc_0/PublicRes.xml"].replace(
            '</ColorSpaces>', '<ColorSpace ID="25" Type="RGB" BitsPerComponent="16">'
            '<Palette><CV>65535 0 32768</CV></Palette></ColorSpace></ColorSpaces>')
        data["Doc_0/Document.xml"] = data["Doc_0/Document.xml"].replace(
            '</CommonData>', '<DefaultCS>25</DefaultCS></CommonData>')
        data["Doc_0/Page.xml"] = data["Doc_0/Page.xml"].replace('CTM="45 0 0 44 -5 -7"/>',
            'CTM="45 0 0 44 -5 -7"><Border LineWidth="2" DashPattern="5 5">'
            '<BorderColor Index="0"/></Border></ImageObject>')
        self.write(data)
        self.convert()
        im = self.raster()
        self.assertEqual(im.getpixel((590, 255)), (255, 0, 128))
        self.assertEqual(im.getpixel((640, 255)), (0, 119, 255))

    def test_multiple_static_annotation_files_on_one_page(self):
        data = comparison_fixture()
        data["Doc_0/Annotations.xml"] = data["Doc_0/Annotations.xml"].replace(
            '</Annotations>', '<Page PageID="1"><FileLoc>Extra.xml</FileLoc></Page></Annotations>')
        data["Doc_0/Extra.xml"] = data["Doc_0/Annot.xml"].replace("10 68", "10 76")
        self.write(data)
        self.convert()
        im = self.raster()
        for y in (710, 790):
            self.assertEqual(im.getpixel((300, y)), (118, 72, 179))

    def test_odd_even_clip_after_translation_and_gradient_stroke(self):
        data = fixture()
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <PathObject Boundary="10 0 90 40" LineWidth="20">
            <Clips><Clip><Area CTM="1 0 0 1 0 5"><Path Boundary="0 0 90 30" Rule="Even-Odd">
            <AbbreviatedData>M0 0L90 0L90 30L0 30C M35 5L55 5L55 25L35 25C</AbbreviatedData>
            </Path></Area></Clip></Clips>
            <StrokeColor><AxialShd StartPoint="0 0" EndPoint="90 0">
            <Segment Position="0"><Color Value="250 0 0"/></Segment>
            <Segment Position="1"><Color Value="0 0 250"/></Segment>
            </AxialShd></StrokeColor>
            <AbbreviatedData>M0 20L90 20</AbbreviatedData></PathObject></Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster()
        self.assertGreater(im.getpixel((155, 180))[0], 210)
        self.assertLess(im.getpixel((155, 180))[1], 35)
        self.assertGreater(im.getpixel((930, 180))[2], 210)
        self.assertLess(im.getpixel((930, 180))[1], 35)
        self.assertEqual(im.getpixel((550, 180)), (255, 255, 255))

    def test_embedded_glyph_cluster_expansion_and_ligature(self):
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
        if not path.is_file():
            self.skipTest("需要本机 Arial 作为临时字体样本")
        data = fixture()
        data["Doc/Res/local.ttf"] = path.read_bytes()
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace(
            '<Font ID="2" FontName="微软雅黑"/>',
            '<Font ID="2" FontName="Local"><FontFile>local.ttf</FontFile></Font>')
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <TextObject Boundary="0 0 120 80" Font="2" Size="14">
            <CGTransform CodePosition="0" CodeCount="1" GlyphCount="2"><Glyphs>36 36</Glyphs></CGTransform>
            <CGTransform CodePosition="1" CodeCount="2" GlyphCount="1"><Glyphs>36</Glyphs></CGTransform>
            <TextCode X="10" Y="20" DeltaX="20 30">   </TextCode></TextObject></Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster().convert("L")
        for start in (100, 300, 600):
            self.assertLess(im.crop((start, 60, start+100, 210)).getextrema()[0], 50)
        self.assertEqual(im.crop((700, 60, 1090, 210)).getextrema()[0], 255)

    def test_embedded_face_and_custom_glyph_with_no_global_registration(self):
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
        if not path.is_file():
            self.skipTest("需要本机 Arial 作为临时字体样本")
        data = fixture()
        data["Doc/Res/local.ttf"] = path.read_bytes()
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace(
            '<Font ID="2" FontName="微软雅黑"/>',
            '<Font ID="2" FontName="Unregistered"><FontFile>local.ttf</FontFile></Font>')
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <TextObject Boundary="0 0 120 80" Font="2" Size="20">
            <CGTransform CodePosition="1" CodeCount="1" GlyphCount="1"><Glyphs>36</Glyphs></CGTransform>
            <TextCode X="10" Y="40" DeltaX="30">A </TextCode></TextObject>
            <TextObject Boundary="70 20 40 30" Font="2" Size="20" Fill="false" Stroke="true" LineWidth="1">
            <StrokeColor Value="220 0 0"/><TextCode X="0" Y="20">A</TextCode></TextObject>
            </Layer></Content></Page>"""
        self.write(data)
        fonts_before = QFontDatabase.families()
        with ZipFile(self.src) as z:
            pkg = ofd._Package(z)
            face = pkg.font("Unregistered", "Doc/Res/local.ttf")
            self.assertTrue(face.raw.isValid())
            self.assertEqual(face.raw.glyphIndexesForString("A"), [36])
        self.convert()
        self.assertEqual(fonts_before, QFontDatabase.families())
        im = self.raster()
        for start in (95, 395, 695):
            region = im.crop((start, 200, start+190, 410))
            self.assertLess(region.convert("L").getextrema()[0], 100)
        self.assertGreater(region.getchannel("R").getextrema()[0], 160)

    def test_stamp_uses_page_resources_and_clipping_only(self):
        data = fixture()
        data["Doc/Doc.xml"] = data["Doc/Doc.xml"].replace(
            "</Document>", "<Annotations>Notes.xml</Annotations></Document>")
        data["Doc/Notes.xml"] = '<Annotations><Page PageID="1"><FileLoc>PageNote.xml</FileLoc></Page></Annotations>'
        data["Doc/Pages/A.xml"] = "<Page><PageRes>Stamp.xml</PageRes></Page>"
        data["Doc/Pages/Stamp.xml"] = """<Res BaseLoc="Res"><MultiMedias>
            <MultiMedia ID="20" Type="Image"><MediaFile>stamp.png</MediaFile></MultiMedia>
            </MultiMedias></Res>"""
        image = BytesIO()
        Image.new("RGBA", (12, 12), (235, 20, 38, 255)).save(image, "PNG")
        data["Doc/Pages/Res/stamp.png"] = image.getvalue()
        data["Doc/PageNote.xml"] = """<PageAnnot>
            <Annot Type="Stamp"><Appearance Boundary="20 10 12 12" Alpha="175">
            <ImageObject Boundary="0 0 20 20" ResourceID="20"/></Appearance></Annot>
            <Annot Type="Stamp" Visible="false"><Appearance Boundary="60 40 12 12">
            <ImageObject Boundary="0 0 12 12" ResourceID="20"/></Appearance></Annot>
            </PageAnnot>"""
        self.write(data)
        self.convert()
        im = self.raster()
        red, green, blue = im.getpixel((270, 180))
        self.assertGreater(red, 210)
        self.assertTrue(65 < green < 135)
        self.assertLess(blue, 150)
        self.assertEqual(im.getpixel((360, 180)), (255, 255, 255))
        self.assertEqual(im.getpixel((655, 465)), (255, 255, 255))

    def test_nested_composite_palette_and_even_odd(self):
        data = fixture()
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace("</Res>", """
            <ColorSpaces><ColorSpace ID="11" Type="RGB"><Palette><CV>0 0 0</CV>
            <CV>0 168 93</CV></Palette></ColorSpace></ColorSpaces>
            <CompositeGraphicUnits><CompositeGraphicUnit ID="10" Width="20" Height="20">
            <Content><PathObject Boundary="0 0 20 20" Stroke="false" Fill="true" Rule="Even-Odd">
            <FillColor ColorSpace="11" Index="1"/>
            <AbbreviatedData>M0 0L20 0L20 20L0 20C M5 5L15 5L15 15L5 15C</AbbreviatedData>
            </PathObject></Content></CompositeGraphicUnit>
            <CompositeGraphicUnit ID="12" Width="40" Height="40">
            <Content><CompositeObject Boundary="10 10 20 20" ResourceID="10"/></Content>
            </CompositeGraphicUnit></CompositeGraphicUnits></Res>""")
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <CompositeObject Boundary="10 0 80 80" ResourceID="12"/>
            </Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster()
        self.assertEqual(im.getpixel((350, 250)), (0, 168, 93))
        self.assertEqual(im.getpixel((500, 400)), (255, 255, 255))
        self.assertEqual(im.getpixel((220, 300)), (255, 255, 255))

    def test_gradient_with_transformed_clip(self):
        data = fixture()
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <PathObject Boundary="10 0 90 40" Fill="true" Stroke="false">
            <Clips><Clip><Area CTM="1 0 0 1 0 10"><Path Boundary="0 0 90 20">
            <AbbreviatedData>M0 0L90 0L90 20L0 20C</AbbreviatedData>
            </Path></Area></Clip></Clips>
            <FillColor><AxialShd StartPoint="0 0" EndPoint="90 0">
            <Segment Position="0"><Color Value="250 0 0"/></Segment>
            <Segment Position="1"><Color Value="0 0 250"/></Segment>
            </AxialShd></FillColor><AbbreviatedData>M0 0L90 0L90 40L0 40C</AbbreviatedData>
            </PathObject></Layer></Content></Page>"""
        self.write(data)
        self.convert()
        im = self.raster()
        self.assertGreater(im.getpixel((160, 160))[0], 210)
        self.assertGreater(im.getpixel((925, 160))[2], 210)
        self.assertEqual(im.getpixel((160, 55)), (255, 255, 255))

    def test_reject_recursive_composite(self):
        data = fixture()
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace("</Res>", """
            <CompositeGraphicUnits><CompositeGraphicUnit ID="10" Width="10" Height="10">
            <Content><CompositeObject Boundary="0 0 10 10" ResourceID="10"/></Content>
            </CompositeGraphicUnit></CompositeGraphicUnits></Res>""")
        data["Doc/Pages/A.xml"] = """<Page><Content><Layer>
            <CompositeObject Boundary="10 10 20 20" ResourceID="10"/>
            </Layer></Content></Page>"""
        self.write(data)
        with self.assertRaisesRegex(ValueError, "循环"):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_failed_second_page_no_partial_pdf(self):
        parts = fixture()
        parts["Doc/Pages/B.xml"] = "<Page><Area><PhysicalBox>0 0 NaN 99</PhysicalBox></Area></Page>"
        self.write(parts)
        with self.assertRaises(ValueError):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_reject_external_reference(self):
        self.write({"OFD.xml": "<OFD><DocBody><DocRoot>https://example.invalid/a.xml</DocRoot></DocBody></OFD>"})
        with self.assertRaises(ValueError):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_no_path_traversal(self):
        self.assertEqual(ofd._key("Doc/Resources", "../Image/a.png"), "Doc/Image/a.png")
        for name in ("../bad", "D:/outside", "\\\\server\\path", "file:///tmp/file", "../../outside"):
            with self.assertRaises(ValueError):
                ofd._key("", name)
        self.write({"../escape": "no"})
        with self.assertRaises(ValueError):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_no_dtd(self):
        xml = '<!DOCTYPE OFD [<!ENTITY data "text">]><OFD>&data;</OFD>'
        self.write({"OFD.xml": xml.encode("utf-16")})
        with self.assertRaisesRegex(ValueError, "DTD"):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_no_oversized_xml(self):
        self.write({"OFD.xml": " " * (8 * ofd.MB + 1)})
        with self.assertRaisesRegex(ValueError, "资源过大"):
            self.convert()
        self.assertFalse(self.dest.exists())

    def test_offsets(self):
        self.assertEqual(ofd._offsets("2 g 4 3.2 -1", 6), [2, 3.2, 3.2, 3.2, 3.2, -1])
        with self.assertRaises(ValueError):
            ofd._offsets("g 2000000000 0", 2)

    def test_reader_consumes_converted_document(self):
        import pdfdesk
        self.write(fixture())
        self.convert()
        ini = str(self.src.with_suffix(".ini"))
        with patch.object(pdfdesk, "QSettings", lambda: QSettings(ini, QSettings.Format.IniFormat)):
            window = pdfdesk.PdfWindow(str(self.dest))
            try:
                self.assertEqual(window.count, 2)
                self.assertGreater(window.sizes[0][0], window.sizes[0][1])
                self.assertLess(window.sizes[1][0], window.sizes[1][1])
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_arc_has_correct_bounds(self):
        circle = ofd._path("M 10 0 A 10 5 0 0 1 -10 0 A 10 5 0 0 1 10 0 C")
        self.assertAlmostEqual(circle.boundingRect().height(), 10)
        self.assertAlmostEqual(circle.boundingRect().width(), 20)
        path = ofd._path("M0 0 A10 5 30 1 0 20 12")
        self.assertGreater(path.elementCount(), 3)
        self.assertEqual((path.currentPosition().x(), path.currentPosition().y()), (20, 12))
        with self.assertRaises(ValueError):
            ofd._path("M 0 0 Q 1")

    def test_image_substitution_mask_clip_and_foreground_annotation(self):
        data = fixture()
        mask = BytesIO()
        Image.new("RGBA", (8, 8), (255, 255, 255, 128)).save(mask, "PNG")
        data["Doc/Res/Mask.png"] = mask.getvalue()
        data["Doc/Res/Bad.png"] = b"broken"
        data["Doc/Resources.xml"] = data["Doc/Resources.xml"].replace("</MultiMedias>", """
            <MultiMedia ID="10"><MediaFile>Mask.png</MediaFile></MultiMedia>
            <MultiMedia ID="11"><MediaFile>Bad.png</MediaFile></MultiMedia></MultiMedias>""")
        data["Doc/Doc.xml"] = data["Doc/Doc.xml"].replace(
            "</Document>", "<Annotations>Notes.xml</Annotations></Document>")
        data["Doc/Notes.xml"] = '<Annotations><Page PageID="1"><FileLoc>Note.xml</FileLoc></Page></Annotations>'
        data["Doc/Note.xml"] = """<PageAnnot><Annot Type="Path"><Appearance Boundary="10 10 15 15">
            <PathObject Boundary="0 0 10 10" Fill="true" Stroke="false"><FillColor Value="0 200 0"/>
            <AbbreviatedData>M0 0L10 0L10 10L0 10C</AbbreviatedData></PathObject></Appearance></Annot></PageAnnot>"""
        data["Doc/Pages/A.xml"] = data["Doc/Pages/A.xml"].replace(
            'ResourceID="1" CTM="20 0 0 20 0 0"/>', """ResourceID="11" Substitution="1" ImageMask="10">
            <Clips><Clip><Area><Path Boundary="0 0 10 20">
            <AbbreviatedData>M0 0 L10 0 L10 20 L0 20 C</AbbreviatedData>
            </Path></Area></Clip></Clips></ImageObject>""")
        self.write(data)
        self.convert()
        doc = pdfium.PdfDocument(str(self.dest))
        try:
            im = doc[0].render(scale=254 / 72).to_pil().convert("RGB")
            self.assertGreater(im.getpixel((155, 155))[1], 150)
            self.assertTrue(90 < im.getpixel((550, 180))[0] < 175)
            self.assertEqual(im.getpixel((645, 180)), (255, 255, 255))
        finally:
            doc.close()


if __name__ == "__main__":
    unittest.main()
