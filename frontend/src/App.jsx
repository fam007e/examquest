import React, { useState, useEffect, useMemo, useRef } from 'react';
import axios from 'axios';
import {
    Search,
    Download,
    FileText,
    BookOpen,
    Filter,
    Loader2,
    ChevronRight,
    ExternalLink,
    Github,
    Star,
    Layers,
    Sparkles,
    ArrowLeft,
    Menu,
    X,
    GraduationCap,
    BookMarked
} from 'lucide-react';
// eslint-disable-next-line no-unused-vars
import { motion, AnimatePresence } from 'framer-motion';
import { getSubjectIcon } from './components/SubjectIcons';

// Override with VITE_API_BASE (see frontend/.env.example) when the backend is not on localhost.
const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000';
// Keep in sync with MAX_MERGE_PAPERS in backend/main.py
const MAX_MERGE_PAPERS = 50;
const SERIES_ORDER = { m: 0, s: 1, w: 2 };

// Oldest first by exam year, then Feb/Mar < May/Jun < Oct/Nov, then by name.
const comparePapers = (a, b) => {
    const ma = a.name.match(/_([msw])(\d{2})_/i);
    const mb = b.name.match(/_([msw])(\d{2})_/i);
    if (ma && mb) {
        const byYear = Number(ma[2]) - Number(mb[2]);
        if (byYear) return byYear;
        const bySeries = SERIES_ORDER[ma[1].toLowerCase()] - SERIES_ORDER[mb[1].toLowerCase()];
        if (bySeries) return bySeries;
    }
    return a.name.localeCompare(b.name, undefined, { numeric: true });
};

const groupRank = (type) => {
    const i = ['qp', 'ms'].indexOf(type);
    return i === -1 ? 99 : i;
};

const loadFavorites = () => {
    try {
        const parsed = JSON.parse(localStorage.getItem('exam_favorites') || '[]');
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return []; // corrupt or unavailable storage must not take the whole app down
    }
};

// Turns an axios error into a message for the user. Blob responses (downloads) carry
// their JSON error body as a Blob, so it has to be read asynchronously.
const describeError = async (err, fallback) => {
    if (!err.response) return 'Cannot reach the ExamQuest backend. Is it running?';
    let data = err.response.data;
    if (data instanceof Blob) {
        try {
            data = JSON.parse(await data.text());
        } catch {
            data = null;
        }
    }
    return typeof data?.detail === 'string' ? data.detail : fallback;
};

const saveBlob = (blob, fileName) => {
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => window.URL.revokeObjectURL(url), 10000);
};

const SkeletonCard = () => (
    <div className="card animate-shimmer">
        <div className="flex justify-between items-start mb-4">
            <div className="w-14 h-14 bg-white/5 rounded-2xl" />
            <div className="w-8 h-8 bg-white/5 rounded-full" />
        </div>
        <div className="space-y-3">
            <div className="h-5 bg-white/5 rounded-lg w-3/4" />
            <div className="h-3 bg-white/5 rounded-lg w-1/2" />
        </div>
    </div>
);

function App() {
    const [boards, setBoards] = useState([]);
    const [selectedBoard, setSelectedBoard] = useState(null);
    const [levels, setLevels] = useState([]);
    const [selectedLevel, setSelectedLevel] = useState(null);
    const [subjects, setSubjects] = useState([]);
    const [searchQuery, setSearchQuery] = useState('');
    const [subjectsLoading, setSubjectsLoading] = useState(false);
    const [papersLoading, setPapersLoading] = useState(false);
    const [merging, setMerging] = useState(false);
    const [error, setError] = useState(null);
    const [selectedSubject, setSelectedSubject] = useState(null);
    const [papers, setPapers] = useState([]);
    const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
    const [favorites, setFavorites] = useState(loadFavorites);

    // Request counters: a response is applied only if no newer request has started since,
    // so quickly switching board/level/subject can never show stale results.
    const boardReq = useRef(0);
    const subjectsReq = useRef(0);
    const papersReq = useRef(0);

    useEffect(() => {
        fetchBoards();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    useEffect(() => {
        try {
            localStorage.setItem('exam_favorites', JSON.stringify(favorites));
        } catch {
            // storage full or unavailable: bookmarks just won't persist
        }
    }, [favorites]);

    const fetchBoards = async () => {
        try {
            const res = await axios.get(`${API_BASE}/boards`);
            setBoards(res.data);
            if (res.data.length > 0) {
                handleBoardSelect(res.data[0]);
            }
        } catch (err) {
            setError(await describeError(err, 'Failed to load examination boards.'));
        }
    };

    const handleBoardSelect = async (board) => {
        const id = ++boardReq.current;
        setSelectedBoard(board);
        setSelectedSubject(null);
        setPapers([]);
        setSearchQuery(''); // Reset search when changing boards
        setMobileMenuOpen(false);
        setError(null);
        try {
            const res = await axios.get(`${API_BASE}/levels/${board.id}`);
            if (id !== boardReq.current) return;
            setLevels(res.data);
            setSelectedLevel(res.data[0]);
            fetchSubjects(board, res.data[0]);
        } catch (err) {
            if (id !== boardReq.current) return;
            setError(await describeError(err, 'Failed to load levels.'));
        }
    };

    const fetchSubjects = async (board, level, { keepSubject = false } = {}) => {
        const id = ++subjectsReq.current;
        setSubjectsLoading(true);
        setSubjects([]);
        if (!keepSubject) setSelectedSubject(null);
        setSearchQuery(''); // Reset search when changing levels
        setError(null);
        try {
            const res = await axios.get(`${API_BASE}/subjects`, {
                params: { source: board.source, board: board.board, level: level }
            });
            if (id !== subjectsReq.current) return;
            setSubjects(res.data);
        } catch (err) {
            if (id !== subjectsReq.current) return;
            // 404 just means "nothing found" and is shown by the empty state
            if (err.response?.status !== 404) {
                setError(await describeError(err, 'Failed to load subjects.'));
            }
        } finally {
            if (id === subjectsReq.current) setSubjectsLoading(false);
        }
    };

    const fetchPapers = async (subject, boardOverride = null) => {
        const id = ++papersReq.current;
        setSelectedSubject(subject);
        setSearchQuery(''); // Reset search when viewing a specific subject
        setPapers([]);
        setPapersLoading(true);
        setError(null);
        try {
            const board = boardOverride || selectedBoard;
            const res = await axios.get(`${API_BASE}/papers`, {
                params: {
                    subject_url: subject.url,
                    board: board.board,
                    source: board.source
                }
            });
            if (id !== papersReq.current) return;
            setPapers(res.data);
        } catch (err) {
            if (id !== papersReq.current) return;
            if (err.response?.status !== 404) {
                setError(await describeError(err, 'Failed to load papers.'));
            }
        } finally {
            if (id === papersReq.current) setPapersLoading(false);
        }
    };

    const handleLevelSelect = (level) => {
        setSelectedLevel(level);
        setSelectedSubject(null);
        setPapers([]);
        fetchSubjects(selectedBoard, level);
    };

    const openBookmark = async (fav) => {
        setSelectedBoard(fav.board);
        setSelectedLevel(fav.level);
        setMobileMenuOpen(false);
        fetchPapers(fav, fav.board);
        // Load the matching subject list too, so "back" shows this board/level and not
        // whatever was open before the bookmark was clicked.
        fetchSubjects(fav.board, fav.level, { keepSubject: true });
        try {
            const res = await axios.get(`${API_BASE}/levels/${fav.board.id}`);
            setLevels(res.data);
        } catch (err) {
            console.error("Failed to sync levels on bookmark click", err);
        }
    };

    const toggleFavorite = (e, subject) => {
        e.stopPropagation();
        const isFav = favorites.some(f => f.url === subject.url);
        if (isFav) {
            setFavorites(favorites.filter(f => f.url !== subject.url));
        } else {
            setFavorites([...favorites, { ...subject, board: selectedBoard, level: selectedLevel }]);
        }
    };

    const downloadPaper = async (paper) => {
        setError(null);
        try {
            const res = await axios.get(`${API_BASE}/download`, {
                params: { url: paper.url, filename: paper.name },
                responseType: 'blob'
            });
            saveBlob(res.data, paper.name);
        } catch (err) {
            setError(await describeError(err, `Failed to download ${paper.name}.`));
        }
    };

    const downloadMerged = async (papersToMerge, fileName) => {
        if (papersToMerge.length === 0 || merging) return;
        if (papersToMerge.length > MAX_MERGE_PAPERS) {
            setError(
                `Too many papers to merge at once (${papersToMerge.length}, max ${MAX_MERGE_PAPERS}). ` +
                'Narrow the list with the search box first.'
            );
            return;
        }

        setMerging(true);
        setError(null);
        try {
            const res = await axios.post(`${API_BASE}/merge`, {
                papers: papersToMerge.map(({ name, url }) => ({ name, url })),
                output_name: fileName
            }, { responseType: 'blob' });
            saveBlob(res.data, fileName);
        } catch (err) {
            setError(await describeError(err, 'Failed to merge papers.'));
        } finally {
            setMerging(false);
        }
    };

    const filteredSubjects = subjects.filter(s =>
        s.name.toLowerCase().includes(searchQuery.toLowerCase())
    );

    const filteredPapers = useMemo(() => {
        const q = searchQuery.toLowerCase();
        return papers
            .filter(p => p.name.toLowerCase().includes(q) || p.type.toLowerCase().includes(q))
            .sort(comparePapers);
    }, [papers, searchQuery]);

    const groupedPapers = useMemo(() => {
        const groups = {};
        filteredPapers.forEach(p => {
            // Backend type is like "qp_1", "ms_2", or "misc"
            const [baseType] = p.type.split('_');
            if (!groups[baseType]) groups[baseType] = { name: baseType === 'qp' ? 'Question Papers' : baseType === 'ms' ? 'Mark Schemes' : 'Other resources', papers: [] };
            groups[baseType].papers.push(p);
        });
        // Stable section order: question papers, mark schemes, everything else
        return Object.fromEntries(
            Object.entries(groups).sort(([a], [b]) => groupRank(a) - groupRank(b))
        );
    }, [filteredPapers]);

    const paperSpecificGroups = useMemo(() => {
        const groups = {};
        filteredPapers.forEach(p => {
            if (p.type.includes('_')) {
                const [type, num] = p.type.split('_');
                if (type === 'qp') {
                    if (!groups[num]) groups[num] = [];
                    groups[num].push(p);
                }
            }
        });
        return groups;
    }, [filteredPapers]);

    const getSubjectCategory = (name) => {
        const n = name.toLowerCase();
        if (n.includes('physics') || n.includes('chem') || n.includes('biol')) return 'science';
        if (n.includes('math') || n.includes('calculus')) return 'math';
        if (n.includes('english') || n.includes('french') || n.includes('language')) return 'languages';
        if (n.includes('history') || n.includes('geograph') || n.includes('econom')) return 'humanities';
        if (n.includes('art') || n.includes('music') || n.includes('design')) return 'arts';
        return 'default';
    };

    return (
        <div className="flex bg-dark-bg min-h-screen text-gray-200">

            {/* Mobile Menu Overlay */}
            <AnimatePresence>
                {mobileMenuOpen && (
                    <motion.div
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        className="fixed inset-0 bg-black/60 backdrop-blur-sm z-40 lg:hidden"
                        onClick={() => setMobileMenuOpen(false)}
                    />
                )}
            </AnimatePresence>

            {/* Sidebar */}
            <aside className={`
        w-80 flex-col border-r border-dark-border glass fixed lg:sticky top-0 h-screen overflow-y-auto z-50
        transition-transform duration-300 ease-out
        ${mobileMenuOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}
        lg:flex
      `}>
                {/* Close button for mobile */}
                <button
                    onClick={() => setMobileMenuOpen(false)}
                    className="absolute top-4 right-4 p-2 rounded-xl bg-white/5 hover:bg-white/10 transition-colors lg:hidden"
                >
                    <X size={20} />
                </button>

                <div className="p-8 border-b border-white/5 space-y-8">
                    {/* Logo */}
                    <div className="flex items-center gap-4">
                        <div className="w-12 h-12 bg-gradient-to-br from-primary to-secondary rounded-2xl flex items-center justify-center shadow-glow">
                            <GraduationCap className="text-white" size={24} />
                        </div>
                        <div>
                            <h1 className="text-xl font-bold gradient-text">ExamQuest</h1>
                            <p className="text-xs text-gray-500 mt-0.5">Past Papers Hub</p>
                        </div>
                    </div>

                    {/* Boards Selection */}
                    <div className="space-y-3">
                        <p className="text-[10px] uppercase tracking-[0.2em] text-gray-500 font-bold ml-1">
                            Examination Boards
                        </p>
                        <div className="space-y-2">
                            {boards.map(board => (
                                <button
                                    key={board.id}
                                    onClick={() => handleBoardSelect(board)}
                                    className={`w-full flex items-center gap-3 px-4 py-3.5 rounded-xl transition-all duration-300 text-sm font-medium group ${selectedBoard?.id === board.id
                                        ? 'bg-gradient-to-r from-primary to-secondary text-white shadow-lg shadow-primary/30'
                                        : 'hover:bg-white/5 text-gray-400 hover:text-gray-200 border border-transparent hover:border-white/10'
                                        }`}
                                >
                                    <Layers size={18} className={selectedBoard?.id === board.id ? '' : 'opacity-60'} />
                                    <div className="flex flex-col items-start min-w-0">
                                        <span className="truncate w-full">{board.board}</span>
                                        <span className={`text-[9px] px-1.5 py-0.5 rounded-md mt-0.5 uppercase tracking-wider font-bold ${selectedBoard?.id === board.id
                                            ? 'bg-white/20 text-white'
                                            : 'bg-white/5 text-gray-500 group-hover:text-gray-400 border border-white/5'
                                            }`}>
                                            {board.source}
                                        </span>
                                    </div>
                                </button>
                            ))}
                        </div>
                    </div>
                </div>

                <div className="flex-1 p-8 space-y-8">
                    {/* Bookmarks */}
                    {favorites.length > 0 && (
                        <div className="space-y-4">
                            <div className="flex items-center gap-2">
                                <BookMarked size={14} className="text-accent-amber" />
                                <p className="text-[10px] uppercase tracking-[0.2em] text-gray-500 font-bold">
                                    Bookmarks ({favorites.length})
                                </p>
                            </div>
                            <div className="space-y-2 max-h-48 overflow-y-auto custom-scrollbar">
                                {favorites.map(fav => (
                                    <button
                                        key={fav.url}
                                        onClick={() => openBookmark(fav)}
                                        className="w-full flex items-center gap-3 px-3 py-2.5 rounded-xl bg-white/5 border border-white/5 hover:border-accent-amber/30 hover:bg-accent-amber/5 transition-all text-xs text-left group"
                                    >
                                        <div className="w-7 h-7 bg-accent-amber/10 rounded-lg flex items-center justify-center group-hover:bg-accent-amber/20 text-accent-amber shrink-0">
                                            <Star size={12} fill="currentColor" />
                                        </div>
                                        <span className="truncate flex-1 text-gray-300 group-hover:text-white">{fav.name}</span>
                                    </button>
                                ))}
                            </div>
                        </div>
                    )}

                    {/* Quick Stats */}
                    <div className="glass rounded-xl p-4 space-y-3">
                        <p className="text-[10px] uppercase tracking-[0.2em] text-gray-500 font-bold">Quick Stats</p>
                        <div className="grid grid-cols-2 gap-3">
                            <div className="text-center p-3 bg-white/5 rounded-lg">
                                <p className="text-lg font-bold text-primary">{subjects.length}</p>
                                <p className="text-[10px] text-gray-500">Subjects</p>
                            </div>
                            <div className="text-center p-3 bg-white/5 rounded-lg">
                                <p className="text-lg font-bold text-accent-emerald">{favorites.length}</p>
                                <p className="text-[10px] text-gray-500">Saved</p>
                            </div>
                        </div>
                    </div>

                    {/* Credits */}
                    <div className="space-y-3">
                        <p className="text-[10px] uppercase tracking-[0.2em] text-gray-500 font-bold ml-1">About</p>
                        <a
                            href="https://github.com/fam007e/examquest"
                            target="_blank"
                            rel="noopener noreferrer"
                            className="flex items-center gap-3 px-4 py-3 rounded-xl bg-white/5 hover:bg-white/10 border border-white/5 hover:border-white/10 transition-all text-xs group"
                        >
                            <Github size={18} className="text-gray-400 group-hover:text-white transition-colors" />
                            <span className="text-gray-400 group-hover:text-white transition-colors">View on GitHub</span>
                        </a>
                    </div>
                </div>
            </aside>

            {/* Main Content */}
            <main className="flex-1 flex flex-col h-screen overflow-hidden">

                {/* Top Header */}
                <header className="px-6 lg:px-10 py-5 border-b border-dark-border flex items-center justify-between gap-4 lg:gap-8 glass sticky top-0 z-10">
                    {/* Mobile Menu Button */}
                    <button
                        onClick={() => setMobileMenuOpen(true)}
                        className="p-2.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 transition-all lg:hidden"
                    >
                        <Menu size={20} />
                    </button>

                    {/* Search Bar */}
                    <div className="relative flex-1 max-w-2xl">
                        <input
                            type="text"
                            placeholder={selectedSubject ? "Search papers, years, series..." : "Search subjects, codes, or topics..."}
                            className="input pl-6 pr-12 py-3.5 rounded-2xl glow-focus"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                        />
                        <Search className="absolute right-4 top-1/2 -translate-y-1/2 text-gray-500" size={20} />
                    </div>

                    {/* Level Pills */}
                    <div className="hidden sm:flex items-center gap-2">
                        {levels.map(level => (
                            <button
                                key={level}
                                onClick={() => handleLevelSelect(level)}
                                className={`px-4 py-2.5 rounded-xl text-xs font-bold transition-all duration-300 whitespace-nowrap ${selectedLevel === level
                                    ? 'bg-primary/20 text-primary border border-primary/30 shadow-glow-sm'
                                    : 'bg-dark-card border border-dark-border text-gray-500 hover:border-white/20 hover:text-gray-300'
                                    }`}
                            >
                                {level}
                            </button>
                        ))}
                    </div>
                </header>

                {/* Mobile Level Selector */}
                <div className="flex sm:hidden gap-2 px-4 py-3 overflow-x-auto border-b border-dark-border bg-dark-bg/80">
                    {levels.map(level => (
                        <button
                            key={level}
                            onClick={() => handleLevelSelect(level)}
                            className={`px-4 py-2 rounded-lg text-xs font-bold shrink-0 transition-all ${selectedLevel === level
                                ? 'bg-primary text-white'
                                : 'bg-white/5 text-gray-500'
                                }`}
                        >
                            {level}
                        </button>
                    ))}
                </div>

                {/* Scrollable Content Area */}
                <div className="flex-1 overflow-y-auto p-6 lg:p-10 custom-scrollbar">
                    {error && (
                        <div
                            role="alert"
                            className="mb-6 flex items-start justify-between gap-4 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300"
                        >
                            <span>{error}</span>
                            <button
                                onClick={() => setError(null)}
                                className="shrink-0 text-red-300 hover:text-white"
                                aria-label="Dismiss error"
                            >
                                <X size={16} />
                            </button>
                        </div>
                    )}
                    <AnimatePresence mode="wait">
                        {!selectedSubject ? (
                            <motion.div
                                key="grid"
                                initial={{ opacity: 0, y: 20 }}
                                animate={{ opacity: 1, y: 0 }}
                                exit={{ opacity: 0, scale: 0.95 }}
                                className="space-y-6"
                            >
                                {/* Section Header */}
                                <div className="flex items-center justify-between">
                                    <div>
                                        <h2 className="text-2xl font-bold">
                                            {selectedBoard?.name || 'Subjects'}
                                        </h2>
                                        <p className="text-gray-500 text-sm mt-1">
                                            {filteredSubjects.length} subjects available • {selectedLevel}
                                        </p>
                                    </div>
                                </div>

                                {/* Subject Grid */}
                                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">
                                    {subjectsLoading ? (
                                        Array.from({ length: 8 }).map((_, i) => <SkeletonCard key={i} />)
                                    ) : filteredSubjects.length > 0 ? (
                                        filteredSubjects.map((subject, idx) => {
                                            const isFav = favorites.some(f => f.url === subject.url);
                                            const category = getSubjectCategory(subject.name);
                                            return (
                                                <motion.div
                                                    layout
                                                    initial={{ opacity: 0, scale: 0.9 }}
                                                    animate={{ opacity: 1, scale: 1 }}
                                                    transition={{ delay: idx * 0.02 }}
                                                    key={subject.url}
                                                    onClick={() => fetchPapers(subject)}
                                                    className={`card-interactive relative group min-h-[180px] flex flex-col justify-between subject-${category}`}
                                                >
                                                    {/* Favorite Button */}
                                                    <button
                                                        onClick={(e) => toggleFavorite(e, subject)}
                                                        className={`absolute top-4 right-4 p-2.5 rounded-xl transition-all z-10 ${isFav
                                                            ? 'text-accent-amber bg-accent-amber/10 hover:bg-accent-amber/20'
                                                            : 'text-gray-600 bg-white/5 opacity-0 group-hover:opacity-100 hover:text-accent-amber hover:bg-accent-amber/10'
                                                            }`}
                                                    >
                                                        <Star size={16} fill={isFav ? "currentColor" : "none"} />
                                                    </button>

                                                    <div className="space-y-4">
                                                        {/* Subject Icon */}
                                                        <div className="w-14 h-14 bg-gradient-to-br from-primary/20 to-secondary/10 rounded-2xl flex items-center justify-center text-primary group-hover:scale-110 transition-transform duration-300">
                                                            {getSubjectIcon(subject.name, "w-7 h-7")}
                                                        </div>

                                                        {/* Subject Info */}
                                                        <div className="space-y-1.5">
                                                            <h3 className="font-bold text-base leading-snug group-hover:text-primary transition-colors line-clamp-2">
                                                                {subject.name}
                                                            </h3>
                                                            <div className="flex items-center gap-2 text-[10px] text-gray-500 font-semibold uppercase tracking-wider">
                                                                <span>{selectedBoard?.board}</span>
                                                                <span className="w-1 h-1 bg-gray-600 rounded-full" />
                                                                <span>{selectedLevel}</span>
                                                            </div>
                                                        </div>
                                                    </div>

                                                    {/* Footer with paper types */}
                                                    <div className="mt-5 flex items-center justify-between">
                                                        <div className="flex gap-1.5">
                                                            <span className="px-2 py-1 text-[10px] font-bold rounded-md paper-qp">QP</span>
                                                            <span className="px-2 py-1 text-[10px] font-bold rounded-md paper-ms">MS</span>
                                                        </div>
                                                        <ChevronRight
                                                            size={18}
                                                            className="text-primary opacity-0 group-hover:opacity-100 group-hover:translate-x-1 transition-all"
                                                        />
                                                    </div>
                                                </motion.div>
                                            );
                                        })
                                    ) : (
                                        <div className="col-span-full flex flex-col items-center justify-center py-32 space-y-4">
                                            <div className="w-24 h-24 bg-white/5 rounded-full flex items-center justify-center">
                                                <Search size={40} className="text-gray-700" />
                                            </div>
                                            <div className="text-center space-y-2">
                                                <p className="text-gray-400 font-medium text-lg">No subjects found</p>
                                                <p className="text-gray-600 text-sm">Try adjusting your search or selecting a different level</p>
                                            </div>
                                        </div>
                                    )}
                                </div>
                            </motion.div>
                        ) : (
                            <motion.div
                                key="papers"
                                initial={{ opacity: 0, x: 20 }}
                                animate={{ opacity: 1, x: 0 }}
                                exit={{ opacity: 0, x: -20 }}
                                className="space-y-8"
                            >
                                {/* Papers Header */}
                                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-5">
                                    <div className="flex items-center gap-5">
                                        <button
                                            onClick={() => setSelectedSubject(null)}
                                            className="w-12 h-12 flex items-center justify-center glass rounded-xl hover:bg-white/10 transition-all shrink-0"
                                        >
                                            <ArrowLeft size={22} />
                                        </button>
                                        <div>
                                            <h2 className="text-2xl lg:text-3xl font-extrabold">{selectedSubject.name}</h2>
                                            <p className="text-gray-500 mt-1">{selectedBoard?.name} • {selectedLevel}</p>
                                        </div>
                                    </div>

                                    <div className="flex flex-wrap items-center gap-3">
                                        {Object.entries(paperSpecificGroups).length > 0 && (
                                            <div className="flex items-center gap-2 mr-2 p-1.5 bg-accent-amber/10 rounded-2xl border border-accent-amber/20">
                                                <div className="flex items-center gap-2 px-3">
                                                    <Sparkles size={14} className="text-accent-amber" />
                                                    <span className="text-[10px] uppercase font-bold tracking-wider text-accent-amber">Smart Merge</span>
                                                </div>
                                                {Object.entries(paperSpecificGroups).sort(([a], [b]) => Number(a) - Number(b)).map(([num, list]) => (
                                                    <button
                                                        key={num}
                                                        onClick={() => downloadMerged(list, `${selectedSubject.name}_Paper_${num}_Merged.pdf`)}
                                                        disabled={merging}
                                                        className="px-3 py-1.5 bg-white/5 hover:bg-accent-amber/20 rounded-xl text-[10px] font-bold transition-all border border-white/5 hover:border-accent-amber/30 group"
                                                    >
                                                        Paper {num} <span className="text-gray-500 group-hover:text-accent-amber/70 font-normal ml-1">({list.length})</span>
                                                    </button>
                                                ))}
                                            </div>
                                        )}
                                        <button
                                            onClick={() => downloadMerged(filteredPapers, `${selectedSubject.name}_merged.pdf`)}
                                            disabled={merging || papersLoading || filteredPapers.length === 0}
                                            className="btn-primary py-3.5 px-6 text-sm disabled:opacity-50 disabled:cursor-not-allowed"
                                        >
                                            {merging ? <Loader2 className="animate-spin" size={18} /> : <Download size={18} />}
                                            <span>{merging ? 'Merging...' : `Merge all (${filteredPapers.length})`}</span>
                                        </button>
                                    </div>
                                </div>

                                {papersLoading ? (
                                    <div className="py-24 flex flex-col items-center gap-4">
                                        <Loader2 className="animate-spin text-primary" size={48} />
                                        <p className="text-gray-500 font-medium animate-pulse">Loading exam papers...</p>
                                    </div>
                                ) : (
                                    <div className="space-y-10">
                                        {Object.entries(groupedPapers).length > 0 ? (
                                            Object.entries(groupedPapers).map(([type, group]) => (
                                                <section key={type} className="space-y-5">
                                                    {/* Section Header */}
                                                    <div className="flex items-center gap-4">
                                                        <div className={`w-1.5 h-8 rounded-full ${type === 'qp' ? 'bg-accent-blue' :
                                                            type === 'ms' ? 'bg-accent-emerald' : 'bg-gray-500'
                                                            }`} />
                                                        <h4 className="text-sm font-bold uppercase tracking-[0.25em] text-gray-400">
                                                            {group.name}
                                                        </h4>
                                                        <span className="px-2.5 py-1 text-xs font-bold rounded-full bg-white/5 text-gray-500">
                                                            {group.papers.length}
                                                        </span>
                                                        <div className="flex-1 border-b border-white/5" />
                                                    </div>

                                                    {/* Papers Grid */}
                                                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                                                        {group.papers.map((paper, idx) => (
                                                            <motion.div
                                                                initial={{ opacity: 0, y: 10 }}
                                                                animate={{ opacity: 1, y: 0 }}
                                                                transition={{ delay: idx * 0.02 }}
                                                                key={paper.url}
                                                                className="glass rounded-xl p-4 flex items-center justify-between group hover:border-primary/30 transition-all"
                                                            >
                                                                <div className="flex items-center gap-4 min-w-0">
                                                                    <div className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ${type === 'qp' ? 'bg-accent-blue/10 text-accent-blue' :
                                                                        type === 'ms' ? 'bg-accent-emerald/10 text-accent-emerald' :
                                                                            'bg-gray-500/10 text-gray-400'
                                                                        }`}>
                                                                        <FileText size={18} />
                                                                    </div>
                                                                    <p className="text-sm font-semibold truncate group-hover:text-primary transition-colors">
                                                                        {paper.name}
                                                                    </p>
                                                                </div>
                                                                <div className="flex items-center gap-1 shrink-0">
                                                                    <a
                                                                        href={paper.url}
                                                                        target="_blank"
                                                                        rel="noopener noreferrer"
                                                                        className="p-2.5 text-gray-500 hover:text-white hover:bg-white/5 rounded-lg transition-all"
                                                                        title="Preview Online"
                                                                    >
                                                                        <ExternalLink size={16} />
                                                                    </a>
                                                                    <button
                                                                        onClick={() => downloadPaper(paper)}
                                                                        className="p-2.5 text-primary hover:bg-primary/10 rounded-lg transition-all"
                                                                        title="Download"
                                                                    >
                                                                        <Download size={16} />
                                                                    </button>
                                                                </div>
                                                            </motion.div>
                                                        ))}
                                                    </div>
                                                </section>
                                            ))
                                        ) : (
                                            <div className="flex flex-col items-center justify-center py-24 space-y-4">
                                                <div className="w-20 h-20 bg-white/5 rounded-full flex items-center justify-center">
                                                    <Search size={32} className="text-gray-700" />
                                                </div>
                                                <div className="text-center space-y-1">
                                                    <p className="text-gray-400 font-medium">No papers match your search</p>
                                                    <p className="text-gray-600 text-xs text-center px-4 max-w-xs">
                                                        Try searching for a different year, series (w, s, m), or paper type (qp, ms)
                                                    </p>
                                                    <button
                                                        onClick={() => setSearchQuery('')}
                                                        className="mt-4 text-primary text-xs font-bold hover:underline"
                                                    >
                                                        Clear Search
                                                    </button>
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                )}
                            </motion.div>
                        )}
                    </AnimatePresence>
                </div>
            </main>
        </div>
    );
}

export default App;
