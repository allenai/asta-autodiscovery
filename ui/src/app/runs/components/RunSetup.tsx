import { useState } from 'react';
import {
    Box,
    TextField,
    Button,
    Typography,
    FormControl,
    Select,
    MenuItem,
    CircularProgress,
    FormHelperText,
    styled,
    Chip,
    FormLabel,
    Accordion,
    AccordionSummary,
    Slider,
    Fade,
    Checkbox,
    IconButton,
    Collapse,
    Link,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import PlayCircleFilledWhiteOutlinedIcon from '@mui/icons-material/PlayCircleFilledWhiteOutlined';
import CheckBoxOutlineBlankIcon from '@mui/icons-material/CheckBoxOutlineBlank';
import DescriptionOutlinedIcon from '@mui/icons-material/DescriptionOutlined';
import CloseIcon from '@mui/icons-material/Close';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import FolderOutlinedIcon from '@mui/icons-material/FolderOutlined';

import { MCTS_SELECTION, useRunSetup } from '@/runs/hooks/useRunSetup';
import DatasetUpload, {
    File as FileCard,
    FileHeader,
    FileHeaderFilename,
    FileHeaderFileMeta,
    FileHeaderActions,
    FileDescription,
    DatasetSchemaTitle,
} from '@/runs/components/DatasetUpload';
import { mkExpandAdvancedSettingsTrackAttrs, mkSubmitRunBtnTrackAttrs } from '@/analytics/runSetup';
import { PRELOADED_DATASETS } from '@/runs/utils/preloadedDatasets';
import type { DatalibDirFromApi, DatalibScope } from '@/api/UserApi';

const DEBOUNCE_SAVE_MS = 3000;

interface RunSetupProps {
    runid: string;
    onSubmitSuccess: () => void;
}

/**
 * Combined component for dataset upload and run configuration.
 *
 * Features:
 * - Upload multiple datasets with descriptions
 * - Configure run parameters (experiments, MCTS selection)
 * - Single page experience with all settings
 * - Submit run when ready
 */
export default function RunSetup({ runid, onSubmitSuccess }: RunSetupProps) {
    const {
        settings,
        creditsAfterRun,
        creditsEnabled,
        experimentsPerCredit,
        freeExperiments,
        outOfCredits,
        creditsAccountError,
        moreCreditsUrl,
        fileUploads,
        maxFileSize,
        fieldErrors,
        isSubmitting,
        isLoading,
        isSaving,
        updateSettings,
        debouncedSaveMetadata,
        handleFileSelect,
        handleFileDescriptionChange,
        handleRemoveFileUpload,
        handleExperimentsChange,
        handleSubmit,
        cancelUpload,
        retryUpload,
        hasAi1Permission,
        selectedDatasetIds,
        togglePreloadedDataset,
        updatePreloadedDescription,
        availableDatalibDirs,
        selectedDatalibDirs,
        selectedGlobalDatalibDirs,
        toggleDatalibDir,
    } = useRunSetup({ runid, onSubmitSuccess, debounceSaveMs: DEBOUNCE_SAVE_MS });

    const isFormDisabled = isSubmitting || isLoading;
    const datasetErrors = fieldErrors.datasets;

    if (isLoading) {
        return (
            <Box
                sx={{
                    display: 'flex',
                    justifyContent: 'center',
                    alignItems: 'center',
                    minHeight: '400px',
                }}>
                <CircularProgress />
            </Box>
        );
    }

    return (
        <Box sx={{ maxWidth: 'md', mx: 'auto', p: 3 }}>
            <SectionHeader>
                <SectionHeaderTitle>Create a new discovery session</SectionHeaderTitle>
                Define your context and upload source files. AutoDiscovery will use your data to
                generate hypotheses, run experiments to statistically refute or accept them and
                reveal surprising insights.
            </SectionHeader>

            <ConfigurationBox className={settings.parentRunId ? 'forked' : ''}>
                {settings.parentRunId && (
                    <ForkedFromBanner>
                        <InfoOutlinedIcon fontSize="small" />
                        <span>
                            Duplicated from{' '}
                            <ForkedFromLink
                                href={`/runs/${settings.parentRunId}`}
                                underline="hover">
                                {settings.parentRunName || settings.parentRunId}
                            </ForkedFromLink>
                            . Review the pre-populated fields below.
                        </span>
                    </ForkedFromBanner>
                )}

                <FormControl fullWidth>
                    <StyledFormLabel error={!!fieldErrors.name}>
                        Discovery session name
                    </StyledFormLabel>
                    <HelperText>Create a unique name to identify these results later.</HelperText>
                    <TextField
                        value={settings.name}
                        onChange={(e) => {
                            updateSettings('name', e.target.value);
                            debouncedSaveMetadata();
                        }}
                        placeholder="New Session 1"
                        disabled={isFormDisabled}
                        required
                        error={!!fieldErrors.name}
                    />
                </FormControl>

                <FormControl fullWidth>
                    <StyledFormLabel error={!!fieldErrors.datasetsDescription}>
                        Dataset context
                    </StyledFormLabel>
                    <HelperText>
                        Describe the origin and nature of the data. Explain how the data was
                        gathered (e.g., collection methods, known gaps). This background helps the
                        system generate more meaningful hypotheses.
                    </HelperText>
                    <TextField
                        multiline
                        rows={3}
                        value={settings.datasetsDescription}
                        onChange={(e) => {
                            updateSettings('datasetsDescription', e.target.value);
                            debouncedSaveMetadata();
                        }}
                        placeholder="e.g., Global migratory bird tracking logs (GPS, species, weather) from 2018–2024. Note: 2020 data is sparse for European routes due to regional sensor downtime."
                        disabled={isFormDisabled}
                        required
                        error={!!fieldErrors.datasetsDescription}
                    />
                </FormControl>

                <FormControl fullWidth>
                    <StyledFormLabel>
                        Domain of datasets <OptionalText>(Optional)</OptionalText>
                    </StyledFormLabel>
                    <HelperText>
                        Specify the research domain to help contextualize hypothesis generation.
                    </HelperText>
                    <TextField
                        value={settings.domain}
                        onChange={(e) => {
                            updateSettings('domain', e.target.value);
                            debouncedSaveMetadata();
                        }}
                        placeholder="e.g., Computer Science"
                        disabled={isFormDisabled}
                    />
                </FormControl>
                <FormControl fullWidth>
                    <StyledFormLabel error={!!datasetErrors}>Source files</StyledFormLabel>
                    <HelperText>
                        {hasAi1Permission
                            ? 'Select preloaded datasets and/or upload source files.'
                            : 'Upload source files for your discovery session.'}
                    </HelperText>

                    {hasAi1Permission && (
                        <>
                            <Box sx={{ display: 'flex', gap: 1, mb: 1, width: '100%' }}>
                                {PRELOADED_DATASETS.map((dataset) => (
                                    <PreloadedDatasetLabel
                                        key={dataset.id}
                                        selected={selectedDatasetIds.has(dataset.id)}>
                                        <Checkbox
                                            checked={selectedDatasetIds.has(dataset.id)}
                                            onChange={() => togglePreloadedDataset(dataset.id)}
                                            disabled={isFormDisabled}
                                            size="small"
                                            icon={<CheckBoxOutlineBlankIcon fontSize="small" />}
                                            checkedIcon={<CheckedIcon />}
                                            sx={{ p: 0 }}
                                        />
                                        {dataset.label}
                                    </PreloadedDatasetLabel>
                                ))}
                            </Box>

                            <Box
                                sx={{
                                    display: 'flex',
                                    flexDirection: 'column',
                                    gap: 1,
                                    mb: selectedDatasetIds.size > 0 ? 2 : 0,
                                }}>
                                {PRELOADED_DATASETS.map((dataset) => (
                                    <Collapse
                                        key={dataset.id}
                                        in={selectedDatasetIds.has(dataset.id)}
                                        unmountOnExit>
                                        <FileCard>
                                            <FileHeader>
                                                <DescriptionOutlinedIcon />
                                                <FileHeaderFilename>
                                                    {dataset.filename}
                                                </FileHeaderFilename>
                                                <FileHeaderFileMeta>
                                                    Preloaded dataset
                                                </FileHeaderFileMeta>
                                                <FileHeaderActions>
                                                    <IconButton
                                                        size="small"
                                                        onClick={() =>
                                                            togglePreloadedDataset(dataset.id)
                                                        }
                                                        disabled={isFormDisabled}
                                                        sx={{ ml: 'auto' }}
                                                        title="Remove dataset">
                                                        <CloseIcon fontSize="small" />
                                                    </IconButton>
                                                </FileHeaderActions>
                                            </FileHeader>
                                            <FileDescription>
                                                <DatasetSchemaTitle>
                                                    Dataset Schema (Optional)
                                                </DatasetSchemaTitle>
                                                Feel free to edit or add additional context to help
                                                guide the analysis.
                                                <TextField
                                                    multiline
                                                    maxRows={3}
                                                    fullWidth
                                                    defaultValue={dataset.description}
                                                    onChange={(e) =>
                                                        updatePreloadedDescription(
                                                            dataset.id,
                                                            e.target.value
                                                        )
                                                    }
                                                    disabled={isFormDisabled}
                                                    sx={{ mt: 1 }}
                                                />
                                            </FileDescription>
                                        </FileCard>
                                    </Collapse>
                                ))}
                            </Box>
                        </>
                    )}
                    <DatasetUpload
                        fileUploads={fileUploads}
                        maxFileSize={maxFileSize}
                        onFileSelect={handleFileSelect}
                        onRemoveFileUpload={handleRemoveFileUpload}
                        onDescriptionChange={handleFileDescriptionChange}
                        onCancelUpload={cancelUpload}
                        onRetryUpload={retryUpload}
                        disabled={isFormDisabled}
                        error={datasetErrors}
                    />
                </FormControl>

                {(availableDatalibDirs.length > 0 ||
                    selectedDatalibDirs.size > 0 ||
                    selectedGlobalDatalibDirs.size > 0) && (
                    <FormControl fullWidth>
                        <StyledFormLabel error={!!datasetErrors}>
                            Data library <OptionalText>(Optional)</OptionalText>
                        </StyledFormLabel>
                        <HelperText>
                            Select directories from the data library. They are mounted read-only
                            into the session as-is, so no upload is needed — useful for large
                            datasets. Unlike source files, which are each described individually, a
                            directory is described to AutoDiscovery as a whole: by its README.md and
                            an overview of the files it contains, from which AutoDiscovery works out
                            which data to use.
                        </HelperText>
                        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                            {DATALIB_GROUPS.map(({ scope, title, subtitle }) => {
                                const available = availableDatalibDirs.filter(
                                    (d) => d.scope === scope
                                );
                                const selected =
                                    scope === 'global'
                                        ? selectedGlobalDatalibDirs
                                        : selectedDatalibDirs;
                                if (available.length === 0 && selected.size === 0) return null;
                                return (
                                    <Box key={scope}>
                                        <DatalibGroupTitle>
                                            {title}
                                            <span> — {subtitle}</span>
                                        </DatalibGroupTitle>
                                        <DatalibPicker
                                            available={available}
                                            selected={selected}
                                            onToggle={(name) => toggleDatalibDir(scope, name)}
                                            disabled={isFormDisabled}
                                        />
                                    </Box>
                                );
                            })}
                        </Box>
                    </FormControl>
                )}
            </ConfigurationBox>

            <SectionHeader sx={{ mt: 3 }}>
                <SectionHeaderTitle>Session settings</SectionHeaderTitle>
                Define the scope and cost of your discovery session.
            </SectionHeader>
            <ConfigurationBox className={settings.parentRunId ? 'forked' : ''}>
                <FormControl>
                    <StyledFormLabel error={!!fieldErrors.nExperiments}>
                        Experiment budget
                    </StyledFormLabel>
                    <HelperText>
                        Set the maximum number of experiments to generate
                        {creditsEnabled && (
                            <>
                                {' '}
                                (
                                <strong>
                                    1 Credit = {experimentsPerCredit}{' '}
                                    {experimentsPerCredit === 1 ? 'Experiment' : 'Experiments'}
                                </strong>
                                {freeExperiments > 0 &&
                                    `; sessions of up to ${freeExperiments} experiments are free while you have credits`}
                                )
                            </>
                        )}{' '}
                        during the exploration. If this is your first session, we recommend starting
                        with a small budget ({'<'}10 experiments) to learn how the system works.
                        Once you're familiar with the output, you can confidently scale up to 50–100
                        experiments per session.
                    </HelperText>
                    <TextField
                        type="number"
                        value={settings.nExperiments}
                        onChange={(e) => handleExperimentsChange(e.target.value)}
                        disabled={isFormDisabled}
                        required
                        error={!!fieldErrors.nExperiments}
                        fullWidth
                    />
                    {creditsEnabled && !outOfCredits && !creditsAccountError && (
                        <RemainingCreditsChip
                            label={`Your credits after this run: ${creditsAfterRun}`}
                        />
                    )}
                    {creditsAccountError && <HelperText error>{creditsAccountError}</HelperText>}
                    {outOfCredits && (
                        <HelperText error>
                            You have no credits left.{' '}
                            {moreCreditsUrl && (
                                <Link
                                    href={moreCreditsUrl}
                                    target="_blank"
                                    rel="noopener noreferrer">
                                    Request more credits on Asta
                                </Link>
                            )}
                        </HelperText>
                    )}
                </FormControl>
                <FormControl fullWidth>
                    <StyledFormLabel>
                        Intent <OptionalText>(Optional)</OptionalText>
                    </StyledFormLabel>
                    <HelperText>
                        Provide high-level guidance to loosely condition the exploration without
                        specifying exact hypotheses. The system will still autonomously navigate the
                        hypothesis space, but can consider your areas of interest during generation.
                    </HelperText>
                    <TextField
                        multiline
                        rows={3}
                        value={settings.intent}
                        onChange={(e) => {
                            updateSettings('intent', e.target.value);
                            debouncedSaveMetadata();
                        }}
                        placeholder="e.g., Focus on how weather patterns impact migration timing and route efficiency"
                        disabled={isFormDisabled}
                    />
                </FormControl>

                <StyledAccordian>
                    <AccordionSummary
                        expandIcon={<ExpandMoreIcon />}
                        aria-controls="panel1-content"
                        id="panel1-header"
                        {...mkExpandAdvancedSettingsTrackAttrs({ runId: runid })}>
                        <Typography component="span">Advanced settings</Typography>
                    </AccordionSummary>

                    <FormControl fullWidth>
                        <StyledFormLabel>Exploration weight</StyledFormLabel>
                        <HelperText>
                            Controls how the system balances exploring new hypothesis directions
                            versus diving deeper into promising ones. Higher values (e.g., 3-5)
                            encourage broader exploration of diverse hypotheses. Lower values (e.g.,
                            1-2) focus more on refining already-promising directions.
                        </HelperText>
                        <TextField
                            type="number"
                            value={settings.explorationWeight}
                            onChange={(e) => {
                                updateSettings('explorationWeight', parseFloat(e.target.value));
                                debouncedSaveMetadata();
                            }}
                            disabled={isFormDisabled}
                        />
                    </FormControl>

                    <FormControl fullWidth>
                        <StyledFormLabel>Search strategy</StyledFormLabel>
                        <HelperText>
                            Determines how the system navigates through nested hypotheses during
                            exploration. MCTS with Progressive Widening (default) gradually expands
                            the search space as more experiments run. UCB1 Recursive greedily
                            prioritizes selection between parent and child nodes.
                        </HelperText>
                        <Select
                            value={settings.mctsSelection}
                            onChange={(e) => {
                                updateSettings('mctsSelection', e.target.value);
                                debouncedSaveMetadata();
                            }}>
                            {Object.values(MCTS_SELECTION).map((option) => (
                                <MenuItem key={option.value} value={option.value}>
                                    {option.label}
                                </MenuItem>
                            ))}
                        </Select>
                    </FormControl>

                    <FormControl fullWidth>
                        <Box
                            sx={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                            }}>
                            <StyledFormLabel>Surprise threshold</StyledFormLabel>
                        </Box>
                        <HelperText>
                            Sets the minimum belief shift required for a discovery to count as
                            "surprising." Higher values (e.g., 0.3-0.5) only flag dramatic findings,
                            while lower values (e.g., 0.05-0.1) capture more subtle discoveries.
                            This affects which hypotheses the system considers worth pursuing.
                        </HelperText>
                        <SurpriseSlider
                            value={settings.surprisalWidth ?? 0}
                            onChange={(_, value) => {
                                updateSettings('surprisalWidth', value as number);
                                debouncedSaveMetadata();
                            }}
                            min={0}
                            max={1}
                            step={0.01}
                            disabled={isFormDisabled}
                            valueLabelDisplay="on"
                        />
                    </FormControl>

                    <FormControl fullWidth>
                        <StyledFormLabel>Evidence weight</StyledFormLabel>
                        <HelperText>
                            Controls how much the system trusts experimental results when updating
                            its beliefs. Higher values (e.g., 2-5) mean the system relies heavily on
                            observed data. Lower values (e.g., 0.5-1) mean it updates its beliefs
                            more cautiously, giving more weight to its initial assumptions.
                        </HelperText>
                        <TextField
                            type="number"
                            value={settings.evidenceWeight}
                            onChange={(e) => {
                                updateSettings('evidenceWeight', parseFloat(e.target.value));
                                debouncedSaveMetadata();
                            }}
                            disabled={isFormDisabled}
                        />
                    </FormControl>
                </StyledAccordian>
            </ConfigurationBox>

            <SubmitButton
                variant="contained"
                size="large"
                startIcon={
                    isSubmitting ? (
                        <CircularProgress size={16} />
                    ) : (
                        <PlayCircleFilledWhiteOutlinedIcon />
                    )
                }
                onClick={handleSubmit}
                disabled={isFormDisabled || Object.keys(fieldErrors).length > 0}
                {...mkSubmitRunBtnTrackAttrs({ runId: runid })}>
                {isSubmitting ? 'Starting...' : 'Start Run'}
            </SubmitButton>

            {/* Save indicator */}
            <Fade in={isSaving} timeout={{ enter: 300, exit: 500 }}>
                <SaveIndicator>
                    <CircularProgress size={20} sx={{ mr: 1 }} />
                    <Typography variant="body2">Saving...</Typography>
                </SaveIndicator>
            </Fade>
        </Box>
    );
}

// Descriptions longer than this (or spanning several lines) get a show more/less toggle.
const DATALIB_DESCRIPTION_PREVIEW_CHARS = 160;

// How many file types a data library row names before lumping the rest into "others".
const DATALIB_NAMED_FILE_TYPES = 3;

/**
 * A terse description of a directory's shape, e.g. "12 csv, 5 tsv, 2 pdf, 14 others".
 * Files without an extension count toward "others". When the server stopped counting,
 * the total is shown as a lower bound.
 */
function formatDatalibFileTypes(dir: DatalibDirFromApi): string | null {
    const types = dir.file_types ?? [];
    const total = dir.file_count ?? types.reduce((sum, t) => sum + t.count, 0);
    if (total === 0) return dir.file_types ? 'No files' : null;
    const named = types.filter((t) => t.ext !== '').slice(0, DATALIB_NAMED_FILE_TYPES);
    const others = total - named.reduce((sum, t) => sum + t.count, 0);
    const parts = named.map((t) => `${t.count.toLocaleString()} ${t.ext}`);
    if (others > 0) parts.push(`${others.toLocaleString()} other${others === 1 ? '' : 's'}`);
    const summary = parts.join(', ');
    return dir.file_count_capped ? `${summary} (first ${total.toLocaleString()} files)` : summary;
}

// Data library groups, in display order. Each is rendered only if it has entries.
const DATALIB_GROUPS: { scope: DatalibScope; title: string; subtitle: string }[] = [
    { scope: 'global', title: 'Shared', subtitle: 'available to all users' },
    { scope: 'user', title: 'Yours', subtitle: 'only available to you' },
];

interface DatalibPickerProps {
    available: DatalibDirFromApi[];
    selected: Set<string>;
    onToggle: (name: string) => void;
    disabled: boolean;
}

/**
 * Multi-select list of data library directories of one scope. Each row shows the
 * directory name and, when present, its README.md as a description. Names that are
 * selected but no longer available (e.g. restored from a draft or duplicated
 * session) are listed too, flagged, so the user can deselect them.
 */
function DatalibPicker({ available, selected, onToggle, disabled }: DatalibPickerProps) {
    const [expanded, setExpanded] = useState<Set<string>>(new Set());
    const availableNames = new Set(available.map((d) => d.name));
    const missing = Array.from(selected)
        .filter((name) => !availableNames.has(name))
        .sort()
        .map((name) => ({ name, description: null, isMissing: true, shape: null }));
    const rows = [
        ...available.map((d) => ({ ...d, isMissing: false, shape: formatDatalibFileTypes(d) })),
        ...missing,
    ];

    const toggleExpanded = (name: string) =>
        setExpanded((prev) => {
            const next = new Set(prev);
            if (next.has(name)) next.delete(name);
            else next.add(name);
            return next;
        });

    return (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            {rows.map(({ name, description, isMissing, shape }) => {
                const isSelected = selected.has(name);
                const isExpanded = expanded.has(name);
                const text = description?.trim() ?? '';
                const isLong =
                    text.length > DATALIB_DESCRIPTION_PREVIEW_CHARS || text.includes('\n');
                return (
                    <DatalibRow key={name} selected={isSelected}>
                        <DatalibRowLabel>
                            <Checkbox
                                checked={isSelected}
                                onChange={() => onToggle(name)}
                                disabled={disabled}
                                size="small"
                                icon={<CheckBoxOutlineBlankIcon fontSize="small" />}
                                checkedIcon={<CheckedIcon />}
                                sx={{ p: 0 }}
                            />
                            <FolderOutlinedIcon fontSize="small" />
                            <DatalibName>{name}</DatalibName>
                            {shape && <DatalibShape>{shape}</DatalibShape>}
                            {isMissing && <DatalibMissing>No longer available</DatalibMissing>}
                        </DatalibRowLabel>
                        {text && (
                            <DatalibDescription className={isExpanded ? 'expanded' : ''}>
                                {text}
                            </DatalibDescription>
                        )}
                        {isLong && (
                            <DatalibMoreLink
                                component="button"
                                type="button"
                                underline="hover"
                                onClick={() => toggleExpanded(name)}
                                aria-expanded={isExpanded}>
                                {isExpanded ? 'Show less' : 'Show more'}
                            </DatalibMoreLink>
                        )}
                    </DatalibRow>
                );
            })}
        </Box>
    );
}

const DatalibGroupTitle = styled(Typography)(({ theme }) => ({
    color: theme.color['cream-100'].hex,
    fontSize: '0.8rem',
    fontWeight: 600,
    marginBottom: theme.spacing(0.75),

    '& > span': {
        color: theme.color['cream-60'].rgba.toString(),
        fontWeight: 400,
    },
}));

const DatalibRow = styled(Box)<{ selected: boolean }>(({ theme, selected }) => ({
    display: 'flex',
    flexDirection: 'column',
    gap: theme.spacing(0.5),
    padding: theme.spacing(1, 1.5),
    borderRadius: theme.shape.borderRadius + 'px',
    border:
        '1px solid ' +
        (selected ? theme.color['green-100'].hex : theme.color['cream-20'].rgba.toString()),
    backgroundColor: selected ? theme.color['cream-4'].rgba.toString() : 'transparent',
    transition: 'all 200ms ease-in-out',

    '&:hover': {
        borderColor: theme.color['green-100'].hex,
    },

    '& .MuiCheckbox-root': {
        color: theme.color['cream-20'].rgba.toString(),
    },
}));

const DatalibRowLabel = styled('label')(({ theme }) => ({
    display: 'flex',
    alignItems: 'center',
    gap: theme.spacing(1),
    color: theme.color['cream-100'].hex,
    cursor: 'pointer',
    userSelect: 'none',

    '& > .MuiSvgIcon-root': {
        color: theme.color['cream-60'].rgba.toString(),
    },
}));

const DatalibName = styled('span')({
    fontWeight: 600,
    fontSize: '0.875rem',
    overflowWrap: 'anywhere',
});

const DatalibShape = styled('span')(({ theme }) => ({
    color: theme.color['cream-60'].rgba.toString(),
    fontSize: '0.8rem',
    marginLeft: 'auto',
    textAlign: 'right',
}));

const DatalibMissing = styled('span')(({ theme }) => ({
    color: theme.color['error-red-100'].hex,
    fontSize: '0.8rem',
    marginLeft: 'auto',
}));

const DatalibDescription = styled(Typography)(({ theme }) => ({
    color: theme.color['cream-80'].rgba.toString(),
    fontSize: '0.8rem',
    whiteSpace: 'pre-wrap',
    overflowWrap: 'anywhere',
    // Align with the directory name (checkbox + icon + gaps)
    paddingLeft: theme.spacing(7),
    display: '-webkit-box',
    WebkitLineClamp: 2,
    WebkitBoxOrient: 'vertical',
    overflow: 'hidden',

    '&.expanded': {
        display: 'block',
        maxHeight: '240px',
        overflowY: 'auto',
    },
}));

const DatalibMoreLink = styled(Link)(({ theme }) => ({
    alignSelf: 'flex-start',
    color: theme.color['green-40'].rgba.toString(),
    fontSize: '0.8rem',
    marginLeft: theme.spacing(7),
})) as typeof Link;

const SectionHeader = styled(Box)(({ theme }) => ({
    color: theme.color['cream-100'].hex,
    margin: theme.spacing(1, 0),
}));

const ForkedFromBanner = styled(Box)(({ theme }) => ({
    alignItems: 'flex-start',
    backgroundColor: theme.color['cream-10'].rgba.toString(),
    borderRadius: '4px',
    color: theme.color['cream-100'].hex,
    display: 'flex',
    fontSize: '0.875rem',
    gap: theme.spacing(1),
    lineHeight: 1.5,
    padding: theme.spacing(2, 2.5),

    '& .MuiSvgIcon-root': {
        color: theme.color['green-40'].rgba.toString(),
        flexShrink: 0,
        marginTop: '1px',
    },
}));

const ForkedFromLink = styled(Link)(({ theme }) => ({
    color: theme.color['green-40'].rgba.toString(),
    fontWeight: 600,
}));

const SectionHeaderTitle = styled(Typography)(({ theme }) => ({
    color: theme.color['green-100'].hex,
    fontSize: '1.25rem',
    fontWeight: 700,
}));

const ConfigurationBox = styled(Box)(({ theme }) => ({
    backgroundColor: theme.color['cream-4'].rgba.toString(),
    borderRadius: '12px',
    display: 'flex',
    flexDirection: 'column',
    gap: theme.spacing(3),
    padding: theme.spacing(3),

    '.MuiInputBase-input': {
        border: '1px solid ' + theme.color['cream-20'].rgba.toString(),
        borderRadius: theme.shape.borderRadius + 'px',
        color: theme.color['cream-100'].hex,
        padding: theme.spacing(2.25),

        '&:hover, &:focus': {
            border: '1px solid ' + theme.color['green-100'].hex,
            transition: 'all 250ms ease-in-out',
        },
    },

    '&.forked .MuiInputBase-input:not(:placeholder-shown), &.forked .MuiSelect-select': {
        borderColor: theme.color['cream-80'].rgba.toString(),
    },

    '&.forked .MuiInputBase-input:hover, &.forked .MuiInputBase-input:focus, &.forked .MuiSelect-select:hover, &.forked .MuiInputBase-root:has(.MuiSelect-select):focus-within .MuiSelect-select':
        {
            borderColor: theme.color['green-100'].hex,
        },

    '.MuiInputBase-root.Mui-error .MuiInputBase-input': {
        border: '1px solid ' + theme.color['error-red-60'].hex,

        '&::placeholder': {
            color: theme.color['error-red-60'].hex,
            opacity: 1,
        },

        '&:hover, &:focus': {
            border: '1px solid ' + theme.color['error-red-60'].hex,
        },
    },

    '.MuiInputBase-input.Mui-disabled': {
        backgroundColor: theme.color['cream-10'].rgba.toString(),
        color: theme.color['cream-60'].rgba.toString(),
        WebkitTextFillColor: theme.color['cream-60'].rgba.toString(),

        '&:hover': {
            border: '1px solid ' + theme.color['cream-20'].rgba.toString(),
        },
    },

    '.MuiOutlinedInput-notchedOutline': {
        border: 'none',
    },

    '.MuiInputBase-multiline': {
        padding: 0,
    },
}));

const StyledFormLabel = styled(FormLabel)(({ theme }) => ({
    color: theme.color['green-40'].hex,
    fontWeight: 700,
    '&.Mui-focused': {
        color: theme.color['green-40'].hex,
    },
    '&.Mui-error': {
        color: theme.color['error-red-100'].hex,
    },
}));

const HelperText = styled(FormHelperText)(({ theme }) => ({
    color: theme.color['cream-80'].rgba.toString(),
    margin: theme.spacing(0.5, 0, 1, 0),
}));

const OptionalText = styled('span')({
    fontWeight: 400,
});

const PreloadedDatasetLabel = styled('label')<{ selected: boolean }>(({ theme, selected }) => ({
    flex: 1,
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'flex-start',
    gap: theme.spacing(1),
    padding: theme.spacing(1),
    borderRadius: theme.shape.borderRadius + 'px',
    border: '1px solid ' + (selected ? 'transparent' : theme.color['cream-20'].rgba.toString()),
    backgroundColor: selected ? theme.color['teal-100'].hex : 'transparent',
    color: selected ? '#fff' : theme.color['cream-100'].hex,
    fontWeight: 600,
    fontSize: '0.875rem',
    cursor: 'pointer',
    transition: 'all 200ms ease-in-out',
    userSelect: 'none',

    '&:hover': {
        borderColor: theme.color['green-100'].hex,
    },

    '& .MuiCheckbox-root': {
        color: selected ? '#fff' : theme.color['cream-20'].rgba.toString(),
    },
}));

const StyledCheckedIcon = styled('svg')(({ theme }) => ({
    '& .check-bg': {
        fill: theme.color['green-100'].hex,
    },
    '& .check-mark': {
        fill: theme.color['dark-teal-100'].hex,
    },
}));

function CheckedIcon() {
    return (
        <StyledCheckedIcon
            width="20"
            height="20"
            viewBox="0 0 24 24"
            xmlns="http://www.w3.org/2000/svg">
            <rect className="check-bg" x="2" y="2" width="20" height="20" rx="3" />
            <path
                className="check-mark"
                d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41L9 16.17z"
            />
        </StyledCheckedIcon>
    );
}

const SubmitButton = styled(Button)(({ theme }) => ({
    '&.MuiButton-root': {
        backgroundColor: theme.color['green-100'].hex,
        color: theme.color['teal-100'].hex,
        marginTop: theme.spacing(3),

        '&.Mui-disabled': {
            backgroundColor: theme.color['gray-60'].rgba.toString(),
        },
    },
}));

const StyledAccordian = styled(Accordion)(({ theme }) => ({
    backgroundColor: 'transparent',
    color: theme.color['green-100'].hex,

    '&:before': {
        content: 'none',
    },

    '.MuiAccordionSummary-root': {
        justifyContent: 'flex-start',
        padding: 0,
    },

    '.MuiAccordionSummary-content, .MuiAccordionSummary-content.Mui-expanded': {
        flexGrow: 0,
        marginRight: theme.spacing(0.75),
    },

    '.MuiAccordionSummary-expandIconWrapper': {
        backgroundColor: theme.color['cream-10'].rgba.toString(),
        color: theme.color['green-100'].rgba.toString(),
    },

    '.MuiAccordion-region': {
        display: 'flex',
        flexDirection: 'column',
        gap: theme.spacing(3),
    },
}));

const RemainingCreditsChip = styled(Chip)(({ theme }) => ({
    alignSelf: 'flex-start',
    backgroundColor: theme.color['cream-10'].rgba.toString(),
    borderRadius: theme.shape.borderRadius + 'px',
    color: theme.color['cream-100'].hex,
    marginTop: theme.spacing(1),
}));

const SurpriseSlider = styled(Slider)(({ theme }) => ({
    '& .MuiSlider-valueLabel': {
        fontSize: '0.875rem',
        top: 45,
        backgroundColor: 'unset',
        color: theme.palette.text.primary,
        '&::before': {
            display: 'none',
        },
        '& *': {
            background: 'transparent',
            color: theme.color['cream-100'].hex,
        },
    },
}));

const SaveIndicator = styled(Box)(({ theme }) => ({
    position: 'fixed',
    bottom: theme.spacing(3),
    right: theme.spacing(3),
    display: 'flex',
    alignItems: 'center',
    backgroundColor: theme.color['cream-10'].rgba.toString(),
    color: theme.color['cream-100'].hex,
    padding: theme.spacing(1.5, 2.5),
    borderRadius: theme.shape.borderRadius * 2,
    boxShadow: `0 4px 12px rgba(0, 0, 0, 0.15)`,
    zIndex: 1000,

    '.MuiCircularProgress-root': {
        color: theme.color['green-100'].hex,
    },
}));
