const { projectPath, schematic, pageId, omit } = __CLI__.args;
const documents = eda.dmt_EditorControl;
const manufacturing = eda.sch_ManufactureData;

async function readBom() {
    const file = await manufacturing.getBomFile('assembly', 'csv');
    if (!file?.size) throw new Error('EDA returned an empty BOM');
    return await file.text();
}

if (omit) {
    const active = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
    if (active?.uuid !== pageId) throw new Error('Unexpected active schematic page');

    for (const [id, ref] of Object.entries(omit)) {
        const before = await eda.sch_PrimitiveComponent.get(id);
        if (before?.getState_Designator() !== ref || before.getState_AddIntoBom() !== true) {
            throw new Error(`Unexpected assembly state for ${ref}`);
        }
        await eda.sch_PrimitiveComponent.modify(id, { addIntoBom: false });
        const after = await eda.sch_PrimitiveComponent.get(id);
        if (after?.getState_AddIntoBom() !== false) throw new Error(`EDA did not exclude ${ref}`);
    }
    await eda.sch_Document.save();
    return await readBom();
}

if (!await eda.dmt_Project.waitForReady(projectPath, 20000)) {
    throw new Error('Project did not become ready');
}
const schematics = await eda.dmt_Schematic.getAllSchematicsInfo();
const matches = schematics.filter(item => item.name === schematic);
if (matches.length !== 1 || matches[0].page.length !== 1) {
    throw new Error(`Expected one schematic named ${schematic} with exactly one page`);
}
const [selected] = matches;
const [page] = selected.page;
const tab = await documents.openDocument(page.uuid);
if (!tab || !await documents.waitForDocumentReady(tab)) throw new Error('Schematic did not open');

const netlist = await manufacturing.getNetlistFile('schematic', 'JLCEDA');
if (!netlist?.size) throw new Error('EDA returned an empty netlist');
const components = await eda.sch_PrimitiveComponent.getAll();
const refs = Object.fromEntries(components.map(component => [
    component.getState_PrimitiveId(), component.getState_Designator(),
]).filter(([, ref]) => ref));

return {
    edaVersion: await eda.sys_Environment.getEditorCurrentVersion(),
    schematic: selected.name,
    schematicId: selected.uuid,
    pageId: page.uuid,
    refs,
    variants: await manufacturing.getAssemblyVariantsConfigs(),
    netlist: JSON.parse(await netlist.text()),
    basisBom: await readBom(),
};
